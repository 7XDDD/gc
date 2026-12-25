"""最小可运行演示：两方自动出兵，跑完一局并打印结算事件。"""
from __future__ import annotations

from engine import (
    Command, Faction, GameConfig, GameState, Node, NodeType,
    DemoSandboxEngine, validate_graph,
)


class GreedyPolicy:
    """对每个己方节点，向第一个非己方邻居发一次出兵指令。"""

    def decide(self, state: GameState, faction: Faction, config: GameConfig) -> list[Command]:
        cmds = []
        for node in state.nodes.values():
            if node.owner != faction or node.troops <= 5:
                continue
            for nb_id in node.neighbors:
                target = state.nodes.get(nb_id)
                if target is not None and target.owner != faction:
                    cmds.append(Command(faction, node.id, nb_id))
                    break
        return cmds


def build_demo_state() -> GameState:
    nodes = {
        "P0": Node(id="P0", owner=Faction.PLAYER, node_type=NodeType.ECONOMY,
                   level=2, resource=120, troops=60, neighbors=["P1", "N1"]),
        "P1": Node(id="P1", owner=Faction.PLAYER, node_type=NodeType.NORMAL,
                   level=1, resource=60, troops=30, neighbors=["P0", "N2"]),
        "N1": Node(id="N1", owner=Faction.NEUTRAL, node_type=NodeType.NORMAL,
                   level=1, resource=40, troops=10, neighbors=["P0", "N2", "E1"]),
        "N2": Node(id="N2", owner=Faction.NEUTRAL, node_type=NodeType.STRATEGIC,
                   level=2, resource=30, troops=25, neighbors=["P1", "N1", "E2"]),
        "E1": Node(id="E1", owner=Faction.ENEMY, node_type=NodeType.ECONOMY,
                   level=2, resource=100, troops=50, neighbors=["N1", "E2"]),
        "E2": Node(id="E2", owner=Faction.ENEMY, node_type=NodeType.NORMAL,
                   level=1, resource=60, troops=30, neighbors=["N2", "E1"]),
    }
    validate_graph(nodes, max_degree=3)
    return GameState(nodes=nodes)


def main() -> None:
    engine = DemoSandboxEngine(GameConfig())
    state = build_demo_state()
    policies = {Faction.PLAYER: GreedyPolicy(), Faction.ENEMY: GreedyPolicy()}
    for _ in range(300):
        engine.step(state, policies)
        if state.winner is not None:
            break
    print(f"tick={state.tick} elapsed={state.elapsed_seconds:.1f}s winner={state.winner}")
    for nid, node in state.nodes.items():
        print(f"  {nid}: {node.owner.value:8s} Lv.{node.level} "
              f"res={node.resource:.1f} troops={node.troops:.1f} timer={node.upgrade_timer:.1f}")
    print(f"events={len(state.events)}, 最后 8 条:")
    for ev in state.events[-8:]:
        print(" ", ev)


if __name__ == "__main__":
    main()
