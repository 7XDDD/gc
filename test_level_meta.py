"""关卡元数据层测试：坐标、折点、标签、切片映射、安全区与点击热区。"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from PIL import Image

import engine
from engine import Faction, Node, NodeType, validate_graph
from framework import GameState
from level_meta import (
    LEVEL_META, SAFE_AREA_LANDSCAPE, SAFE_AREA_PORTRAIT,
    NODE_TYPE_LABELS, build_level_state,
)

ROOT = Path(__file__).resolve().parent
SPRITES = ROOT / "assets" / "sprites"


class TestLevelMeta(unittest.TestCase):
    def test_engine_py_not_polluted_by_render_fields(self):
        src = (ROOT / "engine.py").read_text(encoding="utf-8")
        for token in ("waypoints", "safe_area", "hit_radius", "map_bg", "node_type_labels"):
            self.assertNotIn(token, src)

    def test_meta_topology_matches_engine(self):
        state = build_level_state()
        self.assertTrue(validate_graph(state.nodes, engine.GameConfig().max_node_degree))
        LEVEL_META.validate(state)
        self.assertEqual(set(LEVEL_META.nodes), set(state.nodes))
        self.assertEqual({r.edge for r in LEVEL_META.roads},
                         {frozenset((nid, nb)) for nid, n in state.nodes.items() for nb in n.neighbors})

    def test_all_positions_within_portrait_safe_area(self):
        for nid, meta in LEVEL_META.nodes.items():
            self.assertTrue(SAFE_AREA_PORTRAIT.contains(meta.pos), f"{nid} 超出安全区")
            self.assertGreaterEqual(meta.pos[0], 0.0)
            self.assertLessEqual(meta.pos[1], 1.0)

    def test_roads_have_waypoints_and_valid_surface(self):
        self.assertEqual(len(LEVEL_META.roads), 9)
        for road in LEVEL_META.roads:
            self.assertGreater(len(road.waypoints), 0, f"{road.from_id}->{road.to_id} 缺少折点")
            self.assertIn(road.surface, ("dirt", "bridge"))
            for p in road.waypoints:
                self.assertTrue(0.0 <= p[0] <= 1.0 and 0.0 <= p[1] <= 1.0)

    def test_hotspots_enlarged_beyond_min_touch_target(self):
        for nid, meta in LEVEL_META.nodes.items():
            self.assertGreater(meta.hit_radius, meta.visual_radius)
            self.assertGreaterEqual(2 * meta.hit_radius * 375, LEVEL_META.min_hit_px, f"{nid} 热区过小")

    def test_building_sprites_cover_all_type_and_level_combos(self):
        manifest = json.loads((SPRITES / "manifest.json").read_text(encoding="utf-8"))
        for node_type in NodeType:
            for level in (1, 2, 3):
                key = f"{node_type.value}:{level}"
                self.assertIn(key, manifest["buildings"])
                self.assertTrue((SPRITES / manifest["buildings"][key]["file"]).is_file())
        for nid, meta in LEVEL_META.nodes.items():
            self.assertTrue((ROOT / LEVEL_META.sprite_path(nid, 1)).is_file())
            self.assertTrue((ROOT / LEVEL_META.sprite_path(nid, 3)).is_file())

    def test_soldier_sprites_cover_all_factions_and_poses(self):
        manifest = json.loads((SPRITES / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["soldiers"]), 15)
        for faction in Faction:
            for pose in ("idle_a", "idle_b", "march_a", "march_b", "march_c"):
                info = manifest["soldiers"][f"{faction.value}:{pose}"]
                self.assertTrue((SPRITES / info["file"]).is_file())

    def test_map_background_exists_and_is_portrait(self):
        with Image.open(SPRITES / "map_bg.jpg") as bg:
            self.assertEqual(bg.size, tuple(LEVEL_META.map_size))
            self.assertAlmostEqual(bg.width / bg.height, 9 / 16, places=3)

    def test_orientation_safe_areas(self):
        self.assertGreater(SAFE_AREA_LANDSCAPE.left, SAFE_AREA_PORTRAIT.left)
        self.assertGreater(SAFE_AREA_LANDSCAPE.right, SAFE_AREA_PORTRAIT.right)
        self.assertGreater(SAFE_AREA_LANDSCAPE.top, SAFE_AREA_PORTRAIT.top)

    def test_validation_rejects_broken_meta(self):
        state = build_level_state()
        bad = LEVEL_META
        # 越界坐标
        from dataclasses import replace
        nodes = dict(bad.nodes)
        sample_id = next(iter(nodes))
        nodes[sample_id] = replace(nodes[sample_id], pos=(0.5, 0.02))
        with self.assertRaises(ValueError):
            replace(bad, nodes=nodes).validate(state)
        # 与引擎拓扑不一致
        sample_meta = bad.nodes[sample_id]
        with self.assertRaises(ValueError):
            LEVEL_META.validate(GameState(nodes={sample_id: Node(
                id=sample_id, owner=Faction.PLAYER, node_type=sample_meta.node_type
            )}))


if __name__ == "__main__":
    unittest.main()
