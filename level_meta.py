"""关卡坐标与连线元数据层（不污染 engine.py）。

engine.py 只认节点 id 与无向拓扑；本层单独提供：
  - pos: (x, y)  归一化坐标，基于 9:16 底图（1512x2688）
  - 道路折点 waypoints、路面类型（土路 / 桥梁）
  - 节点类型标签、1→3 级建筑切片与三阵营士兵切片映射
  - 竖屏 / 横屏安全区、放大后的点击热区

所有坐标归一化到 [0, 1]，渲染层按视口做等比变换即可。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from engine import validate_graph
from framework import Faction, GameConfig, GameState, Node, NodeType

Point = tuple[float, float]

NODE_TYPE_LABELS: dict[NodeType, str] = {
    NodeType.NORMAL: "普通地块",
    NodeType.ECONOMY: "经济重镇",
    NodeType.STRATEGIC: "战略要地",
}


@dataclass(frozen=True)
class SafeArea:
    """相对视口的四边安全区比例（避开刘海、状态栏、手势条、侧边）。"""
    top: float
    bottom: float
    left: float
    right: float

    def contains(self, p: Point) -> bool:
        return self.left <= p[0] <= 1.0 - self.right and self.top <= p[1] <= 1.0 - self.bottom

    def to_dict(self) -> dict[str, float]:
        return {"top": self.top, "bottom": self.bottom, "left": self.left, "right": self.right}


SAFE_AREA_PORTRAIT = SafeArea(top=0.06, bottom=0.05, left=0.03, right=0.03)
SAFE_AREA_LANDSCAPE = SafeArea(top=0.08, bottom=0.08, left=0.06, right=0.06)


@dataclass(frozen=True)
class NodeMeta:
    id: str
    pos: Point                      # 归一化坐标，对齐底图上的建筑中心
    node_type: NodeType
    visual_radius: float = 0.052    # 归一化于地图宽度
    hit_radius: float = 0.078       # 放大后的点击热区半径（375px 宽屏下直径 58.5px >= 48px）
    anchor_y: float = 0.62          # 建筑切片脚底锚点（占切片高度比例）

    @property
    def label(self) -> str:
        return NODE_TYPE_LABELS[self.node_type]

    def building_sprite(self, level: int) -> str:
        lv = max(1, min(3, int(level)))
        return f"building_{self.node_type.value}_L{lv}.png"

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "pos": list(self.pos), "node_type": self.node_type.value,
            "label": self.label, "visual_radius": self.visual_radius,
            "hit_radius": self.hit_radius, "anchor_y": self.anchor_y,
        }


@dataclass(frozen=True)
class RoadMeta:
    """一条无向连线及其道路折点（渲染时自动补两端节点 pos）。"""
    from_id: str
    to_id: str
    waypoints: list[Point] = field(default_factory=list)
    surface: str = "dirt"           # "dirt" | "bridge"
    width: float = 0.011            # 归一化于地图宽度

    @property
    def edge(self) -> frozenset[str]:
        return frozenset((self.from_id, self.to_id))

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_id": self.from_id, "to_id": self.to_id,
            "waypoints": [list(p) for p in self.waypoints],
            "surface": self.surface, "width": self.width,
        }


@dataclass(frozen=True)
class LevelMeta:
    map_bg: str = "assets/sprites/map_bg.jpg"
    map_size: tuple[int, int] = (1512, 2688)
    nodes: dict[str, NodeMeta] = field(default_factory=dict)
    roads: list[RoadMeta] = field(default_factory=list)
    safe_portrait: SafeArea = SAFE_AREA_PORTRAIT
    safe_landscape: SafeArea = SAFE_AREA_LANDSCAPE
    min_hit_px: float = 48.0        # 移动端最小可点击直径（px）

    def road_for(self, a: str, b: str) -> RoadMeta | None:
        edge = frozenset((a, b))
        for road in self.roads:
            if road.edge == edge:
                return road
        return None

    def sprite_path(self, node_id: str, level: int) -> str:
        return "assets/sprites/" + self.nodes[node_id].building_sprite(level)

    def soldier_sprite(self, faction: Faction, pose: str = "idle_a") -> str:
        return f"assets/sprites/soldier_{faction.value}_{pose}.png"

    def validate(self, state: GameState, config: GameConfig | None = None) -> None:
        """校验元数据与引擎状态拓扑一致、坐标合法、热区达标。"""
        cfg = config or GameConfig()
        if set(self.nodes) != set(state.nodes):
            raise ValueError("元数据节点集合与引擎状态不一致")
        validate_graph(state.nodes, cfg.max_node_degree)

        engine_edges = {frozenset((nid, nb)) for nid, node in state.nodes.items() for nb in node.neighbors}
        meta_edges = {road.edge for road in self.roads}
        if engine_edges != meta_edges:
            raise ValueError(f"道路连线与引擎拓扑不一致: 仅引擎={engine_edges - meta_edges}, 仅元数据={meta_edges - engine_edges}")

        for nid, meta in self.nodes.items():
            if not (0.0 <= meta.pos[0] <= 1.0 and 0.0 <= meta.pos[1] <= 1.0):
                raise ValueError(f"节点 {nid!r} 坐标越界: {meta.pos}")
            if not self.safe_portrait.contains(meta.pos):
                raise ValueError(f"节点 {nid!r} 落在竖屏安全区外: {meta.pos}")
            if meta.node_type != state.nodes[nid].node_type:
                raise ValueError(f"节点 {nid!r} 类型标签与引擎状态不一致")
            if meta.hit_radius <= meta.visual_radius:
                raise ValueError(f"节点 {nid!r} 点击热区未放大")
            # 以 375px 宽手机为基准校验最小点击直径
            if 2 * meta.hit_radius * 375 < self.min_hit_px:
                raise ValueError(f"节点 {nid!r} 点击热区小于 {self.min_hit_px}px")

        for road in self.roads:
            for p in road.waypoints:
                if not (0.0 <= p[0] <= 1.0 and 0.0 <= p[1] <= 1.0):
                    raise ValueError(f"道路 {road.from_id}->{road.to_id} 折点越界: {p}")
            if road.surface not in ("dirt", "bridge"):
                raise ValueError(f"未知路面类型: {road.surface}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "map_bg": self.map_bg,
            "map_size": list(self.map_size),
            "nodes": {nid: meta.to_dict() for nid, meta in self.nodes.items()},
            "roads": [road.to_dict() for road in self.roads],
            "safe_portrait": self.safe_portrait.to_dict(),
            "safe_landscape": self.safe_landscape.to_dict(),
            "min_hit_px": self.min_hit_px,
            "node_type_labels": {k.value: v for k, v in NODE_TYPE_LABELS.items()},
        }


# ---- 关卡配置：8 个节点，对齐底图上的 8 座建筑；三阵营、三类型、1→3 级齐全 ----

LEVEL_NODES: dict[str, NodeMeta] = {
    "R3": NodeMeta("R3", (0.852, 0.113), NodeType.STRATEGIC),  # 红方主城
    "R2": NodeMeta("R2", (0.748, 0.254), NodeType.NORMAL),     # 红方前哨
    "N1": NodeMeta("N1", (0.496, 0.363), NodeType.STRATEGIC),  # 中央要塞
    "N2": NodeMeta("N2", (0.148, 0.488), NodeType.NORMAL),     # 西侧哨塔
    "N3": NodeMeta("N3", (0.844, 0.488), NodeType.ECONOMY),    # 东侧商镇
    "N4": NodeMeta("N4", (0.489, 0.629), NodeType.NORMAL),     # 中南堡
    "B2": NodeMeta("B2", (0.267, 0.729), NodeType.ECONOMY),    # 蓝方商都
    "B3": NodeMeta("B3", (0.170, 0.875), NodeType.STRATEGIC),  # 蓝方主城
}

LEVEL_ROADS: list[RoadMeta] = [
    RoadMeta("R3", "R2", [(0.822, 0.165), (0.780, 0.215)]),
    RoadMeta("R2", "N1", [(0.665, 0.290), (0.580, 0.340)]),
    RoadMeta("R2", "N3", [(0.880, 0.340), (0.862, 0.420)]),
    RoadMeta("N1", "N2", [(0.410, 0.405), (0.320, 0.432)], surface="bridge"),
    RoadMeta("N1", "N4", [(0.500, 0.480), (0.500, 0.560)], surface="bridge"),
    RoadMeta("N2", "B2", [(0.165, 0.575), (0.205, 0.660)]),
    RoadMeta("N3", "N4", [(0.760, 0.545), (0.660, 0.578)], surface="bridge"),
    RoadMeta("N4", "B2", [(0.400, 0.675), (0.330, 0.710)]),
    RoadMeta("B2", "B3", [(0.220, 0.790), (0.195, 0.835)]),
]

LEVEL_META = LevelMeta(nodes=LEVEL_NODES, roads=LEVEL_ROADS)


def build_level_state(meta: LevelMeta = LEVEL_META) -> GameState:
    """按关卡元数据生成与引擎兼容的初始 GameState（不改 engine.py）。"""
    specs: dict[str, tuple[Faction, int, float, float]] = {
        "R3": (Faction.ENEMY, 3, 120.0, 60.0),
        "R2": (Faction.ENEMY, 2, 80.0, 35.0),
        "N1": (Faction.NEUTRAL, 2, 60.0, 25.0),
        "N2": (Faction.NEUTRAL, 1, 40.0, 12.0),
        "N3": (Faction.NEUTRAL, 2, 90.0, 18.0),
        "N4": (Faction.NEUTRAL, 2, 70.0, 22.0),
        "B2": (Faction.PLAYER, 3, 140.0, 45.0),
        "B3": (Faction.PLAYER, 3, 120.0, 65.0),
    }
    nodes: dict[str, Node] = {}
    for nid, nmeta in meta.nodes.items():
        owner, level, resource, troops = specs[nid]
        nodes[nid] = Node(
            id=nid, owner=owner, node_type=nmeta.node_type, level=level,
            resource=resource, troops=troops,
            neighbors=sorted({r.to_id if r.from_id == nid else r.from_id
                              for r in meta.roads if nid in (r.from_id, r.to_id)}),
        )
    state = GameState(nodes=nodes)
    meta.validate(state)
    return state


def export_meta(path: str | Path, state: GameState | None = None) -> None:
    """导出前端可读的 JSON（含节点元数据、道路折点、安全区与当前引擎状态）。"""
    st = state or build_level_state()
    LEVEL_META.validate(st)
    payload = LEVEL_META.to_dict()
    payload["state"] = {
        "tick": st.tick,
        "elapsed_seconds": st.elapsed_seconds,
        "winner": st.winner.value if st.winner else None,
        "nodes": {
            nid: {
                "id": nid, "owner": n.owner.value, "level": n.level,
                "resource": n.resource, "troops": n.troops,
                "upgrade_timer": n.upgrade_timer,
                "building_sprite": LEVEL_META.sprite_path(nid, n.level),
            }
            for nid, n in st.nodes.items()
        },
        "marches": [
            {"id": m.id, "owner": m.owner.value, "from_id": m.source_id,
             "to_id": m.target_id, "troops": m.troops, "cargo": m.resource_cargo,
             "progress": m.progress}
            for m in st.marches
        ],
    }
    Path(path).write_text(
        __import__("json").dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
