# 节点占领策略沙盒 - 实现说明书（交接开发契约）

> 更新记录：2026-12-25 修订。新增「途中遭遇战」规则与「增援兵力溢出」规则，补充数值基线表与当前工程交付物清单。数值与调参细节另见同文件夹《核心规则数值与工程补充文档》。

## 1. 目标与范围

实现 `SandboxEngine` 的子类 `DemoSandboxEngine`、图校验函数 `validate_graph` 及自动化测试。

只做核心逻辑与确定性模拟，**不绑定具体 UI 框架**；地图坐标、道路折点、美术切片、安全区与云服务属于独立的元数据/渲染/云接入层，**禁止写进 `engine.py`**。

## 2. 硬性约束与已定边界

1. **地图拓扑**：无向图，任意 `Node.neighbors` 长度不得超过 `config.max_node_degree`（默认 3）；建图时校验双向连通、邻居存在、禁止自环与重复边，可选要求整图连通（`validate_graph(..., require_connected=True)`）。非法时抛 `ValueError`。

2. **出兵公式**：
   - `cost_res = node.resource * config.dispatch_resource_ratio`（默认 0.5，即扣 1/2 资源）
   - `max_dispatch_troops = cost_res * config.troops_per_resource`（默认 2，即 `2 * cost_res`）
   - `actual_troops = min(node.troops, max_dispatch_troops)`
   - 扣除 `cost_res` 与 `actual_troops` 后生成 `MarchOrder(troops=actual_troops, resource_cargo=cost_res, issued_tick=state.tick)`。
   - 若 `target_id not in node.neighbors` 或 `node.owner != cmd.actor` 或 `actual_troops <= 0`（或源节点不存在），拒绝该指令并记入 `state.events`。

3. **资源与兵力增长**：
   - 按 `node_type` 与 `level` 计算资源/兵力上限与基础增长率（`ECONOMY` 侧重资源，`STRATEGIC` 侧重防守系数，`NORMAL` 居中；具体表见第 4 节）。
   - 兵力增长率随当前资源充裕度缩放（`abundance = clamp(resource / resource_cap, 0, 1)`，资源耗尽时趋近 0）。
   - 未达兵力上限时正常增长并钳制在上限内；**超出上限时不走普通增长，改走溢出衰减（见第 8 条）**。

4. **节点升级与打断策略**：
   - 仅当 `resource >= resource_cap` 且 `troops >= troops_cap` 时推进 `upgrade_timer`（比较带 `1e-9` 浮点容差）；达 `UPGRADE_DURATION`（默认 5.0 秒）后 `level += 1`、`upgrade_timer = 0`。
   - **兵力超出上限时同样满足 `troops >= troops_cap`，溢出衰减过程中升级计时照常累计。**
   - 未达双满条件时，依据 `config.upgrade_interrupt_policy` 处理：`PAUSE` 保持不变，`RESET` 归零。

5. **行军、途中遭遇与 FIFO 到达结算（核心）**：
   - `_advance_marches` 先更新 `progress += speed * dt`，随后**先结算途中遭遇战**（见第 7 条），再收集本 tick 所有 `progress >= 1.0` 的 `MarchOrder`。
   - 到达列表按本 tick 内到达先后顺序（由 `arrival_fraction` 与 `march.id` 决定，保证确定性）**逐条、依次**结算，不要批量合并同阵营，也不要打乱 `SandboxEngine.step` 的固定 7 阶段顺序。
   - **同阵营增援**（`march.owner == target.owner`，按此刻实时 `target.owner` 判定）：`target.troops += march.troops`（**允许超过 `troops_cap`**）、`target.resource += march.resource_cargo`（**资源仍受 `resource_cap` 截断**）。
   - **敌对/中立攻城**（`march.owner != target.owner`）：
     - 读取**此刻实时** `target.owner`、`target.level`、`target.node_type` 的防守倍率 `def_mult`。
     - `atk_power = march.troops`、`def_power = target.troops * def_mult`。
     - **攻方胜**（`atk_power > def_power`）：`target.owner = march.owner`、`target.level = max(1, target.level - 1)`、`target.upgrade_timer = 0`、`target.troops = min(troops_cap, atk_power - def_power)`（按有效战力线性折算损耗后回填）、`target.resource = min(resource_cap, target.resource + march.resource_cargo)`。
     - **守方胜或平局**：`march.resource_cargo` **直接清零销毁**；`target.troops = max(0, target.troops - atk_power / def_mult)`（防守倍率越大，高防守军磨兵越少），归属与等级不变。

6. **胜负判定**：
   - `eliminate_enemies`：场上无 `ENEMY` 节点且无 `ENEMY` 在途 `MarchOrder` 时判 `PLAYER` 胜（反之亦然）。`ENEMY` 判定包含节点与在途兵团；按契约字面，若双方打光只剩 `NEUTRAL`（无 ENEMY）则判 `PLAYER` 胜。
   - `timed_capture`：达到 `time_limit_seconds` 时按占领节点数判定；节点数平局时按双方总兵力（含在途）决胜，仍平则 `winner = None`。若配置 `target_capture_count`，一方占领节点数达到该值可提前判胜。

7. **途中遭遇战（相向行军拦截，新增）**：
   - 触发条件：两条 `MarchOrder` 位于**同一条边且方向相反**（`ma.source_id == mb.target_id` 且 `ma.target_id == mb.source_id`），归属**敌对**（`ma.owner != mb.owner`，同阵营不拦截），且推进后位置交叉（`pa + pb >= 1.0 - 1e-9`，其中 `pa/pb` 为各自更新后的 `progress`）。
   - 结算时机：在 `_advance_marches` 内、**收集到达之前**结算，保证两拨人不会穿身而过各自到达。
   - 先后顺序：按本 tick 内实际相遇时刻（相遇分数 `t`）升序处理，同刻按两条 `march.id` 排序；**每条兵团每 tick 最多参与一次遭遇战**。
   - 先发/后发判定：后发方为 `issued_tick` 更大者；`issued_tick` 相同时 `march.id` 较大者视为后发。
   - 战力比较：先发有效战力 `early_power = early.troops`；后发有效战力 `late_power = late.troops * ENCOUNTER_LATE_BONUS`（默认 **1.15**，后发方有少量加成）。
     - 一方胜出：胜方 `troops` 按线性战力差折算保留（后发胜：`(late_power - early_power) / ENCOUNTER_LATE_BONUS`；先发胜：`early_power - late_power`），**保留自身 `resource_cargo` 继续行军**；败方兵团移除且 **`resource_cargo` 清零销毁**。
     - 双方有效战力相等：双方同归于尽，两份 `resource_cargo` 均销毁。
   - 全部过程记入 `state.events`（含「途中遭遇」与「后发加成」字样），并返回结构化 `encounter` 变化供前端在道路中点飘字。

8. **增援兵力溢出与衰减（新增）**：
   - 己方增援到达后 `target.troops` 可大于 `troops_cap`；资源不溢出（仍受 `resource_cap` 截断）。
   - 每 tick 超出部分按速率缓慢衰减：`overflow = troops - troops_cap`，`troops -= overflow * OVERFLOW_TROOPS_DECAY * dt`（默认 `OVERFLOW_TROOPS_DECAY = 0.2`，即每秒衰减超出部分的 20%，指数回落且不低于 `troops_cap`）。
   - 衰减期间 `troops > troops_cap`，满足双满中的兵力条件，**正常推进 `upgrade_timer`**（若资源也满，可持续蓄力直至升级）。

## 3. 数值基线（说明书未指定数值时的默认实现）

| 参数 | 值 | 说明 |
|---|---|---|
| `GameConfig.tick_dt` | 0.1 | 固定逻辑步长（秒） |
| `GameConfig.dispatch_resource_ratio` | 0.5 | 出兵资源消耗比例 |
| `GameConfig.troops_per_resource` | 2 | 单位资源可出兵上限倍率 |
| `UPGRADE_DURATION` | 5.0 秒 | 双满蓄力升级所需时间 |
| `ENCOUNTER_LATE_BONUS` | 1.15 | 途中遭遇战：后发方战力加成 |
| `OVERFLOW_TROOPS_DECAY` | 0.2 / 秒 | 增援溢出兵力衰减比例 |

`NODE_PROFILES`（基础值，随 level 缩放）：

| 类型 | resource_cap | troops_cap | resource_growth | troops_growth | def_mult |
|---|---|---|---|---|---|
| `NORMAL` | 100 | 100 | 2.0 | 2.0 | 1.00 |
| `ECONOMY` | 160 | 80 | 4.0 | 1.5 | 0.85 |
| `STRATEGIC` | 80 | 140 | 1.5 | 2.5 | 1.50 |

缩放公式：`cap = base_cap * (1 + 0.5*(level-1))`；`growth 与 def_mult 乘 level 因子 (1 + 0.25*(level-1))`（防守倍率为 `1 + 0.15*(level-1)`）。

## 4. 交付物与验收测试

- `framework.py`：契约骨架与固定 7 阶段 `step` 管线（`MarchOrder` 增加可选字段 `issued_tick: int = 0`，向后兼容）。
- `engine.py`：`DemoSandboxEngine` 与 `validate_graph`（纯逻辑，不含渲染字段）。
- `test_sandbox.py`：当前 36 个核心测试（连同元数据测试共 38 个全过），至少覆盖：
  1. 超过 3 条连边、自环、非双向边的地图被拒绝。
  2. 出兵扣 1/2 资源、受 `2 * cost_res` 与现有兵力双重上限约束，非法指令记入 `events`。
  3. `PAUSE` 与 `RESET` 两种升级打断策略差异，及满蓄力 5 秒升级。
  4. 途中目标易主后，后续到达的同阵营兵团按实时归属走「增援」而非「攻城」；同 tick 先易主后敌方到达转敌对攻城。
  5. 攻城失败 `resource_cargo` 清零销毁；攻城成功入驻目标并触发 `level - 1`。
  6. **途中遭遇战**：相向敌对相遇路上结算、后发 1.15x 加成反杀、同阵营/非相向不拦截、平局同归于尽、先遭遇后到达用剩余兵力攻城。
  7. **增援溢出**：增援后兵力超过 `troops_cap`、超上限兵力按速率缓慢衰减而非瞬间回落、衰减期间升级计时正常推进。
