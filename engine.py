"""节点占领策略沙盒 —— 核心逻辑实现（DemoSandboxEngine + validate_graph）。

对应《交接开发说明书（给下游 AI 的实现契约）》。
无 UI 依赖；同一输入序列始终产生同一结果（确定性模拟）。
"""
from __future__ import annotations

from dataclasses import dataclass

from framework import (
    Command,
    DecisionPolicy,
    Faction,
    GameConfig,
    GameState,
    MarchOrder,
    Node,
    NodeType,
    SandboxEngine,
    UpgradeInterruptPolicy,
)

__all__ = [
    "Faction", "NodeType", "UpgradeInterruptPolicy", "GameConfig",
    "Node", "MarchOrder", "Command", "GameState", "DecisionPolicy",
    "SandboxEngine", "NodeProfile", "NODE_PROFILES", "UPGRADE_DURATION",
    "ENCOUNTER_LATE_BONUS", "OVERFLOW_TROOPS_DECAY", "validate_graph", "DemoSandboxEngine",
]


@dataclass(frozen=True)
class NodeProfile:
    """地块类型基础属性；实际值按 level 缩放。"""
    resource_cap: float
    troops_cap: float
    resource_growth: float
    troops_growth: float
    def_mult: float


# ECONOMY 侧重资源，STRATEGIC 侧重防守系数，NORMAL 居中
NODE_PROFILES: dict[NodeType, NodeProfile] = {
    NodeType.NORMAL: NodeProfile(
        resource_cap=100.0, troops_cap=100.0,
        resource_growth=2.0, troops_growth=2.0, def_mult=1.0,
    ),
    NodeType.ECONOMY: NodeProfile(
        resource_cap=160.0, troops_cap=80.0,
        resource_growth=4.0, troops_growth=1.5, def_mult=0.85,
    ),
    NodeType.STRATEGIC: NodeProfile(
        resource_cap=80.0, troops_cap=140.0,
        resource_growth=1.5, troops_growth=2.5, def_mult=1.5,
    ),
}

UPGRADE_DURATION: float = 5.0  # 双满后升级所需蓄力秒数
ENCOUNTER_LATE_BONUS: float = 1.15  # 途中遭遇战：后发方有效战力加成
OVERFLOW_TROOPS_DECAY: float = 0.2  # 增援超上限兵力：每秒衰减超出部分的 20%（缓慢回落至上限）
_EPS: float = 1e-9


def validate_graph(
    nodes: dict[str, Node],
    max_degree: int = 3,
    *,
    require_connected: bool = False,
) -> bool:
    """校验无向地图。非法时抛 ValueError；合法返回 True。

    校验项：连边数上限、键与 id 一致、禁止自环、禁止重复边、
    邻居存在、边必须双向存在；可选要求整图连通。
    """
    errors: list[str] = []
    for node_id, node in nodes.items():
        if node.id != node_id:
            errors.append(f"节点键 {node_id!r} 与 node.id {node.id!r} 不一致")
        if len(node.neighbors) > max_degree:
            errors.append(f"节点 {node_id!r} 连边数 {len(node.neighbors)} 超过上限 {max_degree}")
        if len(set(node.neighbors)) != len(node.neighbors):
            errors.append(f"节点 {node_id!r} 存在重复连边")
        for nb in node.neighbors:
            if nb == node_id:
                errors.append(f"节点 {node_id!r} 存在自环")
            elif nb not in nodes:
                errors.append(f"节点 {node_id!r} 的邻居 {nb!r} 不存在")
            elif node_id not in nodes[nb].neighbors:
                errors.append(f"边 {node_id!r} -> {nb!r} 不是双向连通")

    if require_connected and nodes:
        start = next(iter(nodes))
        seen = {start}
        stack = [start]
        while stack:
            cur = stack.pop()
            for nb in nodes[cur].neighbors:
                if nb in nodes and nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        if len(seen) != len(nodes):
            errors.append("地图不是整体连通图")

    if errors:
        raise ValueError("非法地图: " + "; ".join(errors))
    return True


class DemoSandboxEngine(SandboxEngine):
    """按交接说明书实现全部 7 个结算阶段。"""

    def __init__(self, config: GameConfig | None = None) -> None:
        super().__init__(config if config is not None else GameConfig())
        self._arrivals: list[MarchOrder] = []

    # ---------- 对外便捷入口 ----------

    def make_state(self, nodes: dict[str, Node]) -> GameState:
        """建图入口：强制走 validate_graph，不合格直接拒绝。"""
        validate_graph(nodes, self.config.max_node_degree)
        return GameState(nodes=nodes)

    def queue_command(self, state: GameState, cmd: Command) -> None:
        """外部（UI / 测试）直接注入指令，在下一 tick 与 policy 指令一同结算。"""
        state.pending_commands.append(cmd)

    # ---------- 可由子类覆写的数值规则 ----------

    def resource_cap(self, node: Node) -> float:
        return NODE_PROFILES[node.node_type].resource_cap * (1.0 + 0.5 * (node.level - 1))

    def troops_cap(self, node: Node) -> float:
        return NODE_PROFILES[node.node_type].troops_cap * (1.0 + 0.5 * (node.level - 1))

    def defense_multiplier(self, node: Node) -> float:
        return NODE_PROFILES[node.node_type].def_mult * (1.0 + 0.15 * (node.level - 1))

    # ---------- 固定结算管线各阶段 ----------

    def _collect_commands(self, state: GameState, policies: dict[Faction, DecisionPolicy]) -> None:
        # 按 faction 字符串顺序遍历，保证多阵营决策顺序确定
        for faction in sorted(policies, key=lambda f: f.value):
            for cmd in policies[faction].decide(state, faction, self.config):
                state.pending_commands.append(cmd)

    def _dispatch_orders(self, state: GameState) -> None:
        commands = list(state.pending_commands)
        state.pending_commands.clear()
        seq = 0
        for cmd in commands:
            node = state.nodes.get(cmd.source_id)
            if node is None:
                state.events.append(f"tick={state.tick} 拒绝出兵: 源节点 {cmd.source_id!r} 不存在")
                continue
            if node.owner != cmd.actor:
                state.events.append(
                    f"tick={state.tick} 拒绝出兵: 节点 {node.id!r} 归属 {node.owner.value} != 指令方 {cmd.actor.value}"
                )
                continue
            if cmd.target_id not in node.neighbors:
                state.events.append(
                    f"tick={state.tick} 拒绝出兵: 目标 {cmd.target_id!r} 不是 {node.id!r} 的邻居"
                )
                continue

            cost_res = node.resource * self.config.dispatch_resource_ratio
            max_dispatch_troops = cost_res * self.config.troops_per_resource
            actual_troops = min(node.troops, max_dispatch_troops)
            if actual_troops <= 0:
                state.events.append(
                    f"tick={state.tick} 拒绝出兵: {node.id!r} 可出兵力 {actual_troops:.4f} <= 0"
                )
                continue

            node.resource -= cost_res
            node.troops -= actual_troops
            march = MarchOrder(
                id=self._next_march_id(state, seq),
                owner=node.owner,
                source_id=node.id,
                target_id=cmd.target_id,
                troops=actual_troops,
                resource_cargo=cost_res,
                issued_tick=state.tick,
            )
            seq += 1
            state.marches.append(march)
            state.events.append(
                f"tick={state.tick} 出兵 {march.id!r}: {node.id!r} -> {cmd.target_id!r} "
                f"troops={actual_troops:.2f}, cargo={cost_res:.2f}"
            )

    @staticmethod
    def _next_march_id(state: GameState, seq: int) -> str:
        base = f"m-{state.tick:06d}-{seq:04d}"
        existing = {m.id for m in state.marches}
        if base not in existing:
            return base
        i = 1
        while f"{base}-{i}" in existing:
            i += 1
        return f"{base}-{i}"

    def _grow_nodes(self, state: GameState) -> None:
        dt = self.config.tick_dt
        for node in state.nodes.values():
            profile = NODE_PROFILES[node.node_type]
            level_factor = 1.0 + 0.25 * (node.level - 1)
            r_cap = self.resource_cap(node)
            t_cap = self.troops_cap(node)

            node.resource = min(r_cap, node.resource + profile.resource_growth * level_factor * dt)
            # 兵力增长随资源充裕度缩放：资源耗尽时趋近 0
            abundance = min(1.0, max(0.0, node.resource / r_cap)) if r_cap > 0 else 0.0
            if node.troops < t_cap:
                node.troops = min(t_cap, node.troops + profile.troops_growth * level_factor * abundance * dt)
            elif node.troops > t_cap:
                # 增援溢出的兵力缓慢回落至上限，不会在下一 tick 被直接抹平
                overflow = node.troops - t_cap
                node.troops = max(t_cap, node.troops - overflow * OVERFLOW_TROOPS_DECAY * dt)

    def _update_upgrade_timers(self, state: GameState) -> None:
        for node in state.nodes.values():
            full = (
                node.resource >= self.resource_cap(node) - _EPS
                and node.troops >= self.troops_cap(node) - _EPS
            )
            if full:
                node.upgrade_timer += self.config.tick_dt
                if node.upgrade_timer >= UPGRADE_DURATION - _EPS:
                    node.level += 1
                    node.upgrade_timer = 0.0
                    state.events.append(f"tick={state.tick} 节点 {node.id!r} 升级至 Lv.{node.level}")
            elif self.config.upgrade_interrupt_policy == UpgradeInterruptPolicy.RESET:
                node.upgrade_timer = 0.0
            # PAUSE: 未双满时保持 upgrade_timer 不变

    def _advance_marches(self, state: GameState) -> None:
        dt = self.config.tick_dt
        prev_progress: dict[str, float] = {}
        for march in state.marches:
            prev_progress[march.id] = march.progress
            march.progress += march.speed * dt

        # 相向敌对兵团在路上相遇时先结算遭遇战，再结算到达
        self._resolve_encounters(state, prev_progress, dt)

        arrivals: list[tuple[float, str, MarchOrder]] = []
        for march in state.marches:
            if march.progress >= 1.0:
                prev = prev_progress[march.id]
                delta = march.speed * dt
                # 按本 tick 内实际到达先后排序；同刻按 march.id 保证确定性
                arrival_fraction = max(0.0, (1.0 - prev) / delta) if delta > 0 else 0.0
                arrivals.append((arrival_fraction, march.id, march))
        arrivals.sort(key=lambda item: (item[0], item[1]))
        self._arrivals = [m for _, _, m in arrivals]

    def _resolve_encounters(
        self, state: GameState, prev_progress: dict[str, float], dt: float
    ) -> None:
        """同一条边相向而行的敌对兵团，位置交叉即在路上结算战斗。

        后发方（issued_tick 更大，同 tick 则 id 更大）获得 ENCOUNTER_LATE_BONUS 战力加成。
        按本 tick 内相遇时刻排序，逐对处理；每条兵团每 tick 最多参与一次遭遇战。
        """
        alive = {m.id: m for m in state.marches}
        ids = list(alive)
        pairs: list[tuple[float, str, str, MarchOrder, MarchOrder]] = []
        for i, a in enumerate(ids):
            ma = alive[a]
            for b in ids[i + 1:]:
                mb = alive[b]
                if ma.owner == mb.owner:
                    continue
                if ma.source_id != mb.target_id or ma.target_id != mb.source_id:
                    continue
                pa = prev_progress[ma.id] + ma.speed * dt
                pb = prev_progress[mb.id] + mb.speed * dt
                if pa + pb < 1.0 - _EPS:
                    continue
                denom = (ma.speed + mb.speed) * dt
                meet_fraction = (
                    max(0.0, min(1.0, (1.0 - prev_progress[ma.id] - prev_progress[mb.id]) / denom))
                    if denom > 0 else 0.0
                )
                pairs.append((meet_fraction, min(a, b), max(a, b), ma, mb))
        pairs.sort(key=lambda item: (item[0], item[1], item[2]))
        removed: set[str] = set()
        for _, _, _, ma, mb in pairs:
            if ma.id in removed or mb.id in removed:
                continue
            self._resolve_one_encounter(state, ma, mb, removed)
        if removed:
            state.marches = [m for m in state.marches if m.id not in removed]

    def _resolve_one_encounter(
        self, state: GameState, ma: MarchOrder, mb: MarchOrder, removed: set[str]
    ) -> None:
        if (ma.issued_tick, ma.id) > (mb.issued_tick, mb.id):
            late, early = ma, mb
        else:
            late, early = mb, ma
        early_power = early.troops
        late_power = late.troops * ENCOUNTER_LATE_BONUS
        if late_power > early_power:
            winner, loser = late, early
            remain = (late_power - early_power) / ENCOUNTER_LATE_BONUS
        elif early_power > late_power:
            winner, loser = early, late
            remain = early_power - late_power
        else:
            winner, loser = None, None
            remain = 0.0

        if winner is not None:
            winner.troops = max(0.0, remain)
            removed.add(loser.id)
            loser.resource_cargo = 0.0  # 败方辎重在路上销毁
            state.events.append(
                f"tick={state.tick} 途中遭遇 {early.id!r} vs {late.id!r} [边 {ma.source_id}->{ma.target_id}]: "
                f"后发加成 {ENCOUNTER_LATE_BONUS:.2f}x, {winner.id!r} 胜, "
                f"剩余 {winner.troops:.2f}, {loser.id!r} 全灭且 cargo 销毁"
            )
        else:
            removed.add(ma.id)
            removed.add(mb.id)
            ma.resource_cargo = 0.0
            mb.resource_cargo = 0.0
            state.events.append(
                f"tick={state.tick} 途中遭遇 {early.id!r} vs {late.id!r} [边 {ma.source_id}->{ma.target_id}]: "
                f"后发加成 {ENCOUNTER_LATE_BONUS:.2f}x, 双方同归于尽, cargo 销毁"
            )

    def _resolve_arrivals_fifo(self, state: GameState) -> None:
        arrivals = self._arrivals
        self._arrivals = []
        if not arrivals:
            arrivals = sorted(
                (m for m in state.marches if m.progress >= 1.0),
                key=lambda m: m.id,
            )
        arrival_ids = {m.id for m in arrivals}
        # 逐条、依次结算，每条都读取此刻实时 target 状态，绝不批量合并同阵营
        for march in arrivals:
            self._resolve_one_arrival(state, march)
        if arrival_ids:
            state.marches = [m for m in state.marches if m.id not in arrival_ids]

    def _resolve_one_arrival(self, state: GameState, march: MarchOrder) -> None:
        target = state.nodes.get(march.target_id)
        if target is None:
            state.events.append(
                f"tick={state.tick} 行军 {march.id!r} 到达但目标 {march.target_id!r} 不存在，撤销"
            )
            return

        # 同阵营增援：按实时 target.owner 判定；兵力可超过上限，超出部分随后缓慢衰减
        if march.owner == target.owner:
            r_cap = self.resource_cap(target)
            before_t, before_r = target.troops, target.resource
            target.troops = target.troops + march.troops
            target.resource = min(r_cap, target.resource + march.resource_cargo)
            state.events.append(
                f"tick={state.tick} 增援 {march.id!r} {march.owner.value} -> {target.id!r}: "
                f"troops +{target.troops - before_t:.2f}, resource +{target.resource - before_r:.2f}"
            )
            return

        # 敌对/中立攻城：读取此刻实时 owner / level / node_type 的防守倍率
        def_mult = self.defense_multiplier(target)
        atk_power = march.troops
        def_power = target.troops * def_mult

        if atk_power > def_power:
            remaining = max(0.0, atk_power - def_power)
            target.owner = march.owner
            target.level = max(1, target.level - 1)
            target.upgrade_timer = 0.0
            target.troops = min(self.troops_cap(target), remaining)
            target.resource = min(
                self.resource_cap(target), target.resource + march.resource_cargo
            )
            state.events.append(
                f"tick={state.tick} 攻城成功 {march.id!r} {march.owner.value} 占领 {target.id!r}: "
                f"Lv.{target.level}, troops={target.troops:.2f}"
            )
        else:
            # 有效战力线性兑换：atk_power / def_mult 把攻方战力折算成等效守军兵力损耗。
            # def_mult 越大扣减越少（高防更耐打）；且由 atk_power <= target.troops * def_mult
            # 可推出 atk_power / def_mult <= target.troops，守军不会扣成负数。
            march.resource_cargo = 0.0
            target.troops = max(0.0, target.troops - atk_power / max(def_mult, _EPS))
            state.events.append(
                f"tick={state.tick} 攻城失败 {march.id!r} {march.owner.value} -> {target.id!r}: "
                f"cargo 销毁, 守军剩余 {target.troops:.2f}"
            )

    def _check_victory(self, state: GameState) -> None:
        if self.config.victory_mode == "eliminate_enemies":
            # 边界语义：ENEMY 判定包含「节点 + 在途行军」。
            # 按契约字面「无 ENEMY 节点且无 ENEMY 在途即 PLAYER 胜」，
            # 因此双方打光、场上只剩 NEUTRAL 时也判 PLAYER 胜，而不是 None。
            enemy_alive = (
                any(n.owner == Faction.ENEMY for n in state.nodes.values())
                or any(m.owner == Faction.ENEMY for m in state.marches)
            )
            player_alive = (
                any(n.owner == Faction.PLAYER for n in state.nodes.values())
                or any(m.owner == Faction.PLAYER for m in state.marches)
            )
            if not enemy_alive:
                state.winner = Faction.PLAYER
            elif not player_alive:
                state.winner = Faction.ENEMY
            return

        if self.config.victory_mode == "timed_capture":
            counts = {
                faction: sum(1 for n in state.nodes.values() if n.owner == faction)
                for faction in (Faction.PLAYER, Faction.ENEMY)
            }
            limit = self.config.target_capture_count
            if limit is not None:
                if counts[Faction.PLAYER] >= limit:
                    state.winner = Faction.PLAYER
                    return
                if counts[Faction.ENEMY] >= limit:
                    state.winner = Faction.ENEMY
                    return
            if (
                self.config.time_limit_seconds is not None
                and state.elapsed_seconds + _EPS >= self.config.time_limit_seconds
            ):
                if counts[Faction.PLAYER] > counts[Faction.ENEMY]:
                    state.winner = Faction.PLAYER
                elif counts[Faction.ENEMY] > counts[Faction.PLAYER]:
                    state.winner = Faction.ENEMY
                else:
                    # 节点数平局：按总兵力（节点 + 在途）决胜，仍平局则 None
                    power = {
                        faction: (
                            sum(n.troops for n in state.nodes.values() if n.owner == faction)
                            + sum(m.troops for m in state.marches if m.owner == faction)
                        )
                        for faction in (Faction.PLAYER, Faction.ENEMY)
                    }
                    if power[Faction.PLAYER] > power[Faction.ENEMY]:
                        state.winner = Faction.PLAYER
                    elif power[Faction.ENEMY] > power[Faction.PLAYER]:
                        state.winner = Faction.ENEMY
                    else:
                        state.winner = None
            return

        raise ValueError(f"未知胜利模式: {self.config.victory_mode!r}")
