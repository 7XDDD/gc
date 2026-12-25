"""节点占领策略沙盒 —— 验收与回归测试。

运行: python -m unittest discover -s . -p "test_sandbox.py" -v
"""
from __future__ import annotations

import copy
import unittest

from engine import (
    Command,
    Faction,
    GameConfig,
    GameState,
    MarchOrder,
    Node,
    NodeType,
    UpgradeInterruptPolicy,
    UPGRADE_DURATION,
    DemoSandboxEngine,
    validate_graph,
)


class NoopPolicy:
    def decide(self, state, faction, config):
        return []


class FixedPolicy:
    def __init__(self, commands):
        self.commands = list(commands)

    def decide(self, state, faction, config):
        return list(self.commands)


def pair_graph(player_troops=80.0, player_resource=100.0, enemy_troops=10.0):
    """最小可跑图：P <-> E，两阵营均在场避免 eliminate_enemies 提前结束。"""
    return {
        "P": Node(
            id="P", owner=Faction.PLAYER, node_type=NodeType.NORMAL,
            level=1, resource=player_resource, troops=player_troops,
            neighbors=["E"],
        ),
        "E": Node(
            id="E", owner=Faction.ENEMY, node_type=NodeType.NORMAL,
            level=1, resource=0.0, troops=enemy_troops,
            neighbors=["P"],
        ),
    }


class TestGraphValidation(unittest.TestCase):
    def test_more_than_three_edges_rejected(self):
        nodes = {
            "C": Node(id="C", owner=Faction.PLAYER, node_type=NodeType.NORMAL,
                      neighbors=["A", "B", "D", "E"]),
            **{
                k: Node(id=k, owner=Faction.NEUTRAL, node_type=NodeType.NORMAL, neighbors=["C"])
                for k in ("A", "B", "D", "E")
            },
        }
        with self.assertRaises(ValueError):
            validate_graph(nodes)
        engine = DemoSandboxEngine(GameConfig())
        with self.assertRaises(ValueError):
            engine.make_state(nodes)

    def test_three_edges_accepted(self):
        nodes = {
            "C": Node(id="C", owner=Faction.PLAYER, node_type=NodeType.NORMAL,
                      neighbors=["A", "B", "D"]),
            **{
                k: Node(id=k, owner=Faction.NEUTRAL, node_type=NodeType.NORMAL, neighbors=["C"])
                for k in ("A", "B", "D")
            },
        }
        self.assertTrue(validate_graph(nodes))

    def test_self_loop_and_asymmetric_edge_rejected(self):
        nodes = pair_graph()
        nodes["P"].neighbors.append("P")
        with self.assertRaises(ValueError):
            validate_graph(nodes)

        nodes = pair_graph()
        nodes["E"].neighbors = []
        with self.assertRaises(ValueError):
            validate_graph(nodes)

        nodes = pair_graph()
        nodes["P"].neighbors.append("GHOST")
        with self.assertRaises(ValueError):
            validate_graph(nodes)


class TestDispatch(unittest.TestCase):
    def test_half_resource_and_double_cap(self):
        """cost_res = 0.5 * resource; troops <= 2 * cost_res 且 <= 现有兵力。"""
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph(player_troops=80.0, player_resource=100.0))
        engine.queue_command(state, Command(Faction.PLAYER, "P", "E"))
        engine._dispatch_orders(state)

        self.assertEqual(len(state.marches), 1)
        march = state.marches[0]
        self.assertAlmostEqual(march.resource_cargo, 50.0)
        self.assertAlmostEqual(march.troops, 80.0)  # min(80, 2*50=100)
        self.assertAlmostEqual(state.nodes["P"].resource, 50.0)
        self.assertAlmostEqual(state.nodes["P"].troops, 0.0)
        self.assertEqual(march.owner, Faction.PLAYER)

        # 现有兵力 200 > 2*cost_res=100，被出兵上限约束
        state2 = engine.make_state(pair_graph(player_troops=200.0, player_resource=100.0))
        engine.queue_command(state2, Command(Faction.PLAYER, "P", "E"))
        engine._dispatch_orders(state2)
        self.assertAlmostEqual(state2.marches[0].troops, 100.0)
        self.assertAlmostEqual(state2.nodes["P"].troops, 100.0)
        self.assertAlmostEqual(state2.nodes["P"].resource, 50.0)

    def test_invalid_commands_rejected_and_logged(self):
        nodes = pair_graph(player_troops=10.0, player_resource=100.0)
        nodes["X"] = Node(id="X", owner=Faction.ENEMY, node_type=NodeType.NORMAL, neighbors=[])
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(nodes)
        engine.queue_command(state, Command(Faction.PLAYER, "P", "X"))     # 非邻居
        engine.queue_command(state, Command(Faction.ENEMY, "P", "E"))     # 非归属
        engine.queue_command(state, Command(Faction.PLAYER, "P", "E"))    # 合法
        engine.queue_command(state, Command(Faction.PLAYER, "P", "E"))    # 兵力已耗尽
        engine._dispatch_orders(state)

        self.assertEqual(len(state.marches), 1)
        rejects = [e for e in state.events if "拒绝出兵" in e]
        self.assertEqual(len(rejects), 3)


class TestUpgradeInterrupt(unittest.TestCase):
    def test_pause_vs_reset(self):
        for policy, expected_timer in (
            (UpgradeInterruptPolicy.PAUSE, 0.2),
            (UpgradeInterruptPolicy.RESET, 0.0),
        ):
            engine = DemoSandboxEngine(
                GameConfig(upgrade_interrupt_policy=policy, victory_mode="timed_capture",
                           time_limit_seconds=100.0)
            )
            state = engine.make_state(pair_graph())
            p = state.nodes["P"]
            p.resource = engine.resource_cap(p)
            p.troops = engine.troops_cap(p)
            for _ in range(2):  # 双满 2 tick -> timer = 0.2
                engine.step(state, {})
            self.assertAlmostEqual(p.upgrade_timer, 0.2)
            self.assertEqual(p.level, 1)

            # 打断双满条件
            p.resource = 0.0
            p.troops = 0.0
            engine.step(state, {})
            self.assertAlmostEqual(p.upgrade_timer, expected_timer)
            self.assertEqual(p.level, 1)

    def test_full_nodes_upgrade_after_duration(self):
        engine = DemoSandboxEngine(
            GameConfig(victory_mode="timed_capture", time_limit_seconds=100.0)
        )
        state = engine.make_state(pair_graph())
        p = state.nodes["P"]
        p.resource = engine.resource_cap(p)
        p.troops = engine.troops_cap(p)
        for _ in range(int(UPGRADE_DURATION / engine.config.tick_dt)):
            engine.step(state, {})
        self.assertEqual(p.level, 2)
        self.assertAlmostEqual(p.upgrade_timer, 0.0)


class TestFifoArrivals(unittest.TestCase):
    def test_owner_change_mid_march_turns_second_arrival_into_reinforcement(self):
        """m1 先到攻下 T，m2 后到按实时归属走增援，而非攻城。"""
        engine = DemoSandboxEngine(GameConfig())
        nodes = {
            "P1": Node(id="P1", owner=Faction.PLAYER, node_type=NodeType.NORMAL, neighbors=["T"]),
            "P2": Node(id="P2", owner=Faction.PLAYER, node_type=NodeType.NORMAL, neighbors=["T"]),
            "T": Node(id="T", owner=Faction.ENEMY, node_type=NodeType.NORMAL,
                      level=2, resource=0.0, troops=1.0, neighbors=["P1", "P2"]),
            "E": Node(id="E", owner=Faction.ENEMY, node_type=NodeType.NORMAL, neighbors=[]),
        }
        state = engine.make_state(nodes)
        state.marches = [
            MarchOrder(id="m1", owner=Faction.PLAYER, source_id="P1", target_id="T",
                       troops=10.0, resource_cargo=8.0, progress=0.99, speed=0.25),
            MarchOrder(id="m2", owner=Faction.PLAYER, source_id="P2", target_id="T",
                       troops=5.0, resource_cargo=3.0, progress=0.98, speed=0.25),
        ]
        engine._advance_marches(state)
        engine._resolve_arrivals_fifo(state)

        t = state.nodes["T"]
        # m1: def_mult(Lv2 NORMAL)=1.15, def_power=1.15 -> 攻方胜
        #     owner=PLAYER, level=1, troops=10-1.15=8.85, resource=8
        # m2: 实时 owner 已是 PLAYER -> 增援 troops=8.85+5=13.85, resource=11
        self.assertEqual(t.owner, Faction.PLAYER)
        self.assertEqual(t.level, 1)
        self.assertAlmostEqual(t.troops, 13.85, places=6)
        self.assertAlmostEqual(t.resource, 11.0, places=6)
        self.assertEqual(state.marches, [])
        self.assertTrue(any("攻城成功" in e and "m1" in e for e in state.events))
        self.assertTrue(any("增援" in e and "m2" in e for e in state.events))

    def test_fifo_order_matters_within_same_tick(self):
        """同 tick 到达顺序由 arrival_fraction / march.id 决定，逐条结算不合并。"""
        engine = DemoSandboxEngine(GameConfig())
        nodes = pair_graph(enemy_troops=1.0)
        state = engine.make_state(nodes)
        state.marches = [
            MarchOrder(id="a_first", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=10.0, resource_cargo=4.0, progress=0.99, speed=0.25),
            MarchOrder(id="b_second", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=3.0, resource_cargo=2.0, progress=0.98, speed=0.25),
        ]
        engine._advance_marches(state)
        engine._resolve_arrivals_fifo(state)
        self.assertEqual(state.nodes["E"].owner, Faction.PLAYER)
        self.assertAlmostEqual(state.nodes["E"].troops, 10.0 - 1.0 + 3.0)
        self.assertAlmostEqual(state.nodes["E"].resource, 6.0)

    def test_fifo_cross_faction_reversal_within_same_tick(self):
        """同 tick 内 A 先攻下目标，B 紧跟到达时按实时归属对 A 打攻城，且用实时等级算防守倍率。"""
        engine = DemoSandboxEngine(GameConfig())
        nodes = {
            "P": Node(id="P", owner=Faction.PLAYER, node_type=NodeType.NORMAL, neighbors=["T"]),
            "T": Node(id="T", owner=Faction.ENEMY, node_type=NodeType.NORMAL,
                      level=2, resource=0.0, troops=1.0, neighbors=["P", "E"]),
            "E": Node(id="E", owner=Faction.ENEMY, node_type=NodeType.NORMAL, neighbors=["T"]),
        }
        state = engine.make_state(nodes)
        state.marches = [
            MarchOrder(id="a1", owner=Faction.PLAYER, source_id="P", target_id="T",
                       troops=10.0, resource_cargo=8.0, progress=0.99, speed=0.25),
            MarchOrder(id="b1", owner=Faction.ENEMY, source_id="E", target_id="T",
                       troops=4.0, resource_cargo=3.0, progress=0.98, speed=0.25),
        ]
        engine._advance_marches(state)
        engine._resolve_arrivals_fifo(state)

        t = state.nodes["T"]
        # a1 先到: def_mult(Lv2)=1.15 -> 攻方胜, owner=PLAYER, level=1, troops=8.85, resource=8
        # b1 后到: 实时 owner=PLAYER -> 敌对攻城, def_mult(Lv1)=1.0, def_power=8.85 >= 4 -> 守方胜
        #          守军 8.85 - 4/1.0 = 4.85, cargo 销毁
        self.assertEqual(t.owner, Faction.PLAYER)
        self.assertEqual(t.level, 1)
        self.assertAlmostEqual(t.troops, 4.85, places=6)
        self.assertAlmostEqual(t.resource, 8.0, places=6)
        self.assertEqual(state.marches, [])
        self.assertIn("攻城成功 'a1'", state.events[0])
        self.assertIn("攻城失败 'b1'", state.events[1])
        self.assertIn("cargo 销毁", state.events[1])

    def test_same_tick_owner_flip_then_enemy_arrival(self):
        """回归：同 tick 先易主，后到的原守方兵团（发令时是增援）必须按实时归属转为敌对攻城。"""
        engine = DemoSandboxEngine(GameConfig())
        nodes = {
            "P": Node(id="P", owner=Faction.PLAYER, node_type=NodeType.NORMAL, neighbors=["T"]),
            "T": Node(id="T", owner=Faction.ENEMY, node_type=NodeType.NORMAL,
                      level=2, resource=0.0, troops=1.0, neighbors=["P", "E"]),
            "E": Node(id="E", owner=Faction.ENEMY, node_type=NodeType.NORMAL, neighbors=["T"]),
        }
        state = engine.make_state(nodes)
        state.marches = [
            MarchOrder(id="flip", owner=Faction.PLAYER, source_id="P", target_id="T",
                       troops=10.0, resource_cargo=8.0, progress=0.99, speed=0.25),
            MarchOrder(id="ex_ally", owner=Faction.ENEMY, source_id="E", target_id="T",
                       troops=20.0, resource_cargo=6.0, progress=0.975, speed=0.25),
        ]
        engine._advance_marches(state)
        engine._resolve_arrivals_fifo(state)

        t = state.nodes["T"]
        # flip 先到攻下 T: owner=PLAYER, level=1, troops=8.85, resource=8
        # ex_ally 发令时与 T 同属 ENEMY（增援），到达时 T 已归 PLAYER -> 敌对攻城
        #   def_mult(Lv1)=1.0, def_power=8.85, atk=20 > 8.85 -> ENEMY 夺回, level=1,
        #   troops=20-8.85=11.15, resource=8+6=14
        self.assertEqual(t.owner, Faction.ENEMY)
        self.assertEqual(t.level, 1)
        self.assertAlmostEqual(t.troops, 11.15, places=6)
        self.assertAlmostEqual(t.resource, 14.0, places=6)
        self.assertEqual(state.marches, [])
        self.assertEqual(len(state.events), 2)
        self.assertIn("攻城成功 'flip'", state.events[0])
        self.assertIn("攻城成功 'ex_ally'", state.events[1])
        self.assertFalse(any("增援" in e for e in state.events))


class TestSiege(unittest.TestCase):
    def test_failed_siege_destroys_cargo(self):
        engine = DemoSandboxEngine(GameConfig())
        nodes = pair_graph(enemy_troops=20.0)
        nodes["E"].level = 2  # NORMAL Lv2 def_mult=1.15 -> def_power=23
        state = engine.make_state(nodes)
        state.marches = [
            MarchOrder(id="m_fail", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=10.0, resource_cargo=7.0, progress=0.99, speed=0.25),
        ]
        engine._advance_marches(state)
        engine._resolve_arrivals_fifo(state)

        march = state.marches[0] if state.marches else None
        e = state.nodes["E"]
        # 结算后行军被移除；cargo 在结算时清零销毁
        self.assertIsNone(march)
        self.assertEqual(e.owner, Faction.ENEMY)
        self.assertEqual(e.level, 2)
        self.assertAlmostEqual(e.troops, 20.0 - 10.0 / 1.15, places=6)
        self.assertAlmostEqual(e.resource, 0.0)
        self.assertTrue(any("cargo 销毁" in ev for ev in state.events))

    def test_successful_siege_captures_and_delevels(self):
        engine = DemoSandboxEngine(GameConfig())
        nodes = pair_graph(enemy_troops=5.0)
        nodes["E"].node_type = NodeType.STRATEGIC
        nodes["E"].level = 3  # def_mult=1.5*(1+0.3)=1.95, def_power=9.75
        state = engine.make_state(nodes)
        state.marches = [
            MarchOrder(id="m_win", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=30.0, resource_cargo=12.0, progress=0.99, speed=0.25),
        ]
        engine._advance_marches(state)
        engine._resolve_arrivals_fifo(state)

        e = state.nodes["E"]
        self.assertEqual(e.owner, Faction.PLAYER)
        self.assertEqual(e.level, 2)
        self.assertAlmostEqual(e.upgrade_timer, 0.0)
        self.assertAlmostEqual(e.troops, 30.0 - 9.75, places=6)
        self.assertAlmostEqual(e.resource, 12.0)
        self.assertEqual(state.marches, [])

    def test_failed_siege_cargo_field_zeroed_during_resolution(self):
        """直接核对单条结算时 cargo 字段确实被清零销毁。"""
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph(enemy_troops=50.0))
        march = MarchOrder(id="m", owner=Faction.PLAYER, source_id="P", target_id="E",
                           troops=5.0, resource_cargo=9.0)
        engine._resolve_one_arrival(state, march)
        self.assertEqual(march.resource_cargo, 0.0)
        self.assertEqual(state.nodes["E"].owner, Faction.ENEMY)

    def test_high_defense_node_takes_less_attrition(self):
        """同等攻方兵力下，高防节点（STRATEGIC）失败守军损耗更小，验证 A/D 折算语义。"""
        engine = DemoSandboxEngine(GameConfig())
        for node_type, expected_loss in (
            (NodeType.NORMAL, 10.0),
            (NodeType.STRATEGIC, 10.0 / 1.5),
        ):
            state = engine.make_state(pair_graph(enemy_troops=20.0))
            state.nodes["E"].node_type = node_type
            march = MarchOrder(id="m", owner=Faction.PLAYER, source_id="P", target_id="E",
                               troops=10.0, resource_cargo=7.0)
            engine._resolve_one_arrival(state, march)
            self.assertEqual(state.nodes["E"].owner, Faction.ENEMY)
            self.assertAlmostEqual(20.0 - state.nodes["E"].troops, expected_loss, places=6)
            self.assertEqual(march.resource_cargo, 0.0)
        self.assertLess(10.0 / 1.5, 10.0)


class TestGrowthAndVictory(unittest.TestCase):
    def test_troop_growth_scales_with_resource_abundance(self):
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph(player_troops=10.0, player_resource=0.0))
        engine._grow_nodes(state)
        self.assertLess(state.nodes["P"].troops - 10.0, 1e-3)  # 资源刚从 0 增长，兵力增长趋近 0

        state2 = engine.make_state(pair_graph(player_troops=10.0, player_resource=100.0))
        engine._grow_nodes(state2)
        self.assertGreater(state2.nodes["P"].troops - 10.0, 0.1)
        self.assertGreater(state2.nodes["P"].troops, state.nodes["P"].troops)

    def test_eliminate_enemies_waits_for_in_transit_marches(self):
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph(enemy_troops=0.0))
        state.nodes["E"].owner = Faction.PLAYER  # 场上已无 ENEMY 节点，但仍有 ENEMY 在途
        state.marches = [
            MarchOrder(id="enemy_march", owner=Faction.ENEMY, source_id="E", target_id="P",
                       troops=5.0, resource_cargo=0.0, progress=0.1, speed=0.25),
        ]
        engine._check_victory(state)
        self.assertIsNone(state.winner)

        state.marches = []
        engine._check_victory(state)
        self.assertEqual(state.winner, Faction.PLAYER)

    def test_neutral_only_map_declares_player_victory(self):
        """双方打光只剩 NEUTRAL 时，按契约字面「无 ENEMY 即 PLAYER 胜」判定。"""
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph())
        state.nodes["P"].owner = Faction.NEUTRAL
        state.nodes["E"].owner = Faction.NEUTRAL
        engine._check_victory(state)
        self.assertEqual(state.winner, Faction.PLAYER)

    def test_timed_capture_decides_by_node_count(self):
        cfg = GameConfig(victory_mode="timed_capture", time_limit_seconds=1.0)
        engine = DemoSandboxEngine(cfg)
        state = engine.make_state(pair_graph())
        state.nodes["P"].resource = engine.resource_cap(state.nodes["P"])
        engine._check_victory(state)
        self.assertIsNone(state.winner)
        state.elapsed_seconds = 1.0
        engine._check_victory(state)
        self.assertEqual(state.winner, Faction.PLAYER)

    def test_deterministic_full_run(self):
        def run():
            cfg = GameConfig(victory_mode="timed_capture", time_limit_seconds=5.0)
            engine = DemoSandboxEngine(cfg)
            state = engine.make_state(pair_graph(player_troops=30.0, player_resource=60.0))
            policies = {
                Faction.PLAYER: FixedPolicy([Command(Faction.PLAYER, "P", "E")]),
                Faction.ENEMY: NoopPolicy(),
            }
            for _ in range(60):
                engine.step(state, policies)
            return state

        a, b = run(), run()
        self.assertEqual(a.tick, b.tick)
        self.assertEqual(a.winner, b.winner)
        self.assertEqual(a.events, b.events)
        self.assertEqual(a.marches, b.marches)
        self.assertEqual(a.nodes, b.nodes)
        self.assertIsNotNone(a.winner)


class TestEncounters(unittest.TestCase):
    def test_opposing_enemy_marches_clash_on_road_with_late_bonus(self):
        """相向敌对兵团在路上交叉即结算；后发方带 1.15x 加成，可反杀兵力略多的先发方。"""
        from engine import ENCOUNTER_LATE_BONUS
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph())
        before = copy.deepcopy(state.nodes)
        m_early = MarchOrder(
            id="m_early", owner=Faction.PLAYER, source_id="P", target_id="E",
            troops=10.0, resource_cargo=5.0, progress=0.48, speed=0.25, issued_tick=0,
        )
        m_late = MarchOrder(
            id="m_late", owner=Faction.ENEMY, source_id="E", target_id="P",
            troops=9.0, resource_cargo=4.0, progress=0.48, speed=0.25, issued_tick=1,
        )
        state.marches = [m_early, m_late]
        engine._advance_marches(state)

        # 9 * 1.15 = 10.35 > 10 -> 后发 m_late 胜，剩余 (10.35 - 10) / 1.15
        self.assertEqual([m.id for m in state.marches], ["m_late"])
        self.assertAlmostEqual(m_late.troops, (9.0 * ENCOUNTER_LATE_BONUS - 10.0) / ENCOUNTER_LATE_BONUS, places=6)
        self.assertAlmostEqual(m_late.resource_cargo, 4.0)  # 胜方辎重继续前进
        self.assertEqual(m_early.resource_cargo, 0.0)       # 败方辎重销毁
        self.assertEqual(state.nodes, before)               # 路上结算，未触达节点
        self.assertTrue(any("途中遭遇" in e and "后发加成" in e for e in state.events))

    def test_late_bonus_not_applied_to_early_faction(self):
        """同为 10 兵，后发方凭加成胜出；若双方同 tick 发令则先发/后发按 id 决定且无平局误判。"""
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph())
        state.marches = [
            MarchOrder(id="a", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=10.0, resource_cargo=3.0, progress=0.48, issued_tick=0),
            MarchOrder(id="b", owner=Faction.ENEMY, source_id="E", target_id="P",
                       troops=10.0, resource_cargo=2.0, progress=0.48, issued_tick=0),
        ]
        engine._advance_marches(state)
        # 同 tick 发令，id 较大者 b 视为后发 -> 10*1.15 > 10
        self.assertEqual([m.id for m in state.marches], ["b"])
        self.assertAlmostEqual(state.marches[0].troops, (10.0 * 1.15 - 10.0) / 1.15, places=6)

    def test_same_faction_opposing_marches_do_not_clash(self):
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph())
        state.marches = [
            MarchOrder(id="a", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=10.0, resource_cargo=3.0, progress=0.48, issued_tick=0),
            MarchOrder(id="b", owner=Faction.PLAYER, source_id="E", target_id="P",
                       troops=10.0, resource_cargo=2.0, progress=0.48, issued_tick=1),
        ]
        engine._advance_marches(state)
        self.assertEqual(len(state.marches), 2)
        self.assertFalse(any("途中遭遇" in e for e in state.events))

    def test_non_opposing_marches_do_not_clash(self):
        engine = DemoSandboxEngine(GameConfig())
        nodes = pair_graph()
        nodes["X"] = Node(id="X", owner=Faction.ENEMY, node_type=NodeType.NORMAL,
                          troops=10.0, neighbors=["P"])
        nodes["P"].neighbors.append("X")
        state = engine.make_state(nodes)
        state.marches = [
            MarchOrder(id="a", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=10.0, resource_cargo=3.0, progress=0.48, issued_tick=0),
            MarchOrder(id="b", owner=Faction.ENEMY, source_id="X", target_id="P",
                       troops=10.0, resource_cargo=2.0, progress=0.48, issued_tick=1),
        ]
        engine._advance_marches(state)
        self.assertEqual(len(state.marches), 2)
        self.assertFalse(any("途中遭遇" in e for e in state.events))

    def test_encounter_tie_annihilates_both(self):
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph())
        m1 = MarchOrder(id="a", owner=Faction.PLAYER, source_id="P", target_id="E",
                        troops=10.0, resource_cargo=3.0, progress=0.48, issued_tick=0)
        m2 = MarchOrder(id="b", owner=Faction.ENEMY, source_id="E", target_id="P",
                        troops=10.0 / 1.15, resource_cargo=2.0, progress=0.48, issued_tick=1)
        state.marches = [m1, m2]
        engine._advance_marches(state)
        self.assertEqual(state.marches, [])
        self.assertEqual(m1.resource_cargo, 0.0)
        self.assertEqual(m2.resource_cargo, 0.0)
        self.assertTrue(any("同归于尽" in e for e in state.events))

    def test_encounter_then_survivor_arrives_with_remaining_troops(self):
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph(enemy_troops=1.0))
        state.marches = [
            MarchOrder(id="a", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=20.0, resource_cargo=4.0, progress=0.99, issued_tick=0),
            MarchOrder(id="b", owner=Faction.ENEMY, source_id="E", target_id="P",
                       troops=5.0, resource_cargo=2.0, progress=0.99, issued_tick=1),
        ]
        engine.step(state, {})
        # 遭遇先扣：20 - 5*1.15 = 14.25；再到达攻城：E Lv1 NORMAL 守军 1 -> 胜，剩余 13.25
        self.assertEqual(state.nodes["E"].owner, Faction.PLAYER)
        self.assertAlmostEqual(state.nodes["E"].troops, 14.25 - 1.0, places=3)
        self.assertTrue(any("途中遭遇" in e for e in state.events))
        self.assertTrue(any("攻城成功" in e for e in state.events))


class TestOverflowReinforcement(unittest.TestCase):
    def test_reinforcement_exceeds_troops_cap(self):
        engine = DemoSandboxEngine(GameConfig())
        state = engine.make_state(pair_graph())
        t = state.nodes["E"]
        t.owner = Faction.PLAYER  # E 归我方，触发同阵营增援
        t.troops = engine.troops_cap(t)
        t.resource = engine.resource_cap(t)
        cap = engine.troops_cap(t)
        state.marches = [
            MarchOrder(id="r1", owner=Faction.PLAYER, source_id="P", target_id="E",
                       troops=40.0, resource_cargo=20.0, progress=0.99, speed=0.25),
        ]
        engine._advance_marches(state)
        engine._resolve_arrivals_fifo(state)
        self.assertGreater(t.troops, cap)  # 增援兵力不再被上限截断
        self.assertEqual(t.resource, engine.resource_cap(t))  # 资源仍受上限约束

    def test_overflow_decays_slowly_and_counts_upgrade_time(self):
        from engine import OVERFLOW_TROOPS_DECAY
        cfg = GameConfig(victory_mode="timed_capture", time_limit_seconds=100.0)
        engine = DemoSandboxEngine(cfg)
        state = engine.make_state(pair_graph())
        t = state.nodes["P"]
        t.resource = engine.resource_cap(t)
        t.troops = engine.troops_cap(t)
        cap = engine.troops_cap(t)
        overflow = 30.0
        t.troops = cap + overflow

        # 一 tick 后：超出部分按 OVERFLOW_TROOPS_DECAY*dt 衰减，而不是直接掉回 cap
        engine._grow_nodes(state)
        expected = (cap + overflow) - overflow * OVERFLOW_TROOPS_DECAY * cfg.tick_dt
        self.assertAlmostEqual(t.troops, expected, places=6)
        self.assertGreater(t.troops, cap)

        # 持续超上限期间，升级计时正常累计（双满条件 troops >= cap 成立）
        timer_before = t.upgrade_timer
        for _ in range(10):
            engine._grow_nodes(state)
            engine._update_upgrade_timers(state)
        self.assertGreater(t.upgrade_timer, timer_before)
        self.assertGreater(t.troops, cap)  # 尚未衰减完，仍高于上限


if __name__ == "__main__":
    unittest.main()
