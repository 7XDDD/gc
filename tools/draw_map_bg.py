"""按当前 level_meta 的节点 pos 与道路折点重新绘制地图底图。

- 土路严格沿 LEVEL_ROADS 折线绘制（与行军路线 100% 一致）
- 河流穿过三座桥所在路段，桥画在路河交点
- 不画任何静态士兵；节点位置只画草地坪，建筑由切片叠加
- 原始底图 Gemini_Generated_Image (2).jpeg 保留不删

用法: python tools/draw_map_bg.py
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from level_meta import LEVEL_META

W, H = LEVEL_META.map_size
RNG = random.Random(20261225)


def to_px(p):
    return (p[0] * W, p[1] * H)


def poly_points(road):
    return [to_px(LEVEL_META.nodes[road.from_id].pos)] + [to_px(p) for p in road.waypoints] + [to_px(LEVEL_META.nodes[road.to_id].pos)]


def dist_point_polyline(p, pts):
    px, py = p
    best = float("inf")
    for i in range(len(pts) - 1):
        (x1, y1), (x2, y2) = pts[i], pts[i + 1]
        dx, dy = x2 - x1, y2 - y1
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
        best = min(best, math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)))
    return best


def smooth_curve(ctrl, steps=24):
    """Catmull-Rom 样条，让河道自然弯曲。"""
    pts = [ctrl[0]] + list(ctrl) + [ctrl[-1]]
    out = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for s in range(steps):
            t = s / steps
            t2, t3 = t * t, t * t * t
            x = 0.5 * ((2 * p1[0]) + (-p0[0] + p2[0]) * t + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2 + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3)
            y = 0.5 * ((2 * p1[1]) + (-p0[1] + p2[1]) * t + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2 + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3)
            out.append((x, y))
    out.append(ctrl[-1])
    return out


def draw_rotated_box(draw, center, length, width, angle_deg, fill, outline=None, ow=1):
    cx, cy = center
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    corners = [(-length / 2, -width / 2), (length / 2, -width / 2), (length / 2, width / 2), (-length / 2, width / 2)]
    pts = [(cx + x * ca - y * sa, cy + x * sa + y * ca) for x, y in corners]
    draw.polygon(pts, fill=fill, outline=outline, width=ow)
    return pts


def build_grass():
    low = RNG.random(), RNG.random(), RNG.random()
    small = np.random.default_rng(7).uniform(0, 1, (48, 28))
    noise_img = Image.fromarray((small * 255).astype(np.uint8)).resize((W, H), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(18))
    n = np.asarray(noise_img).astype(np.float32) / 255.0  # 0..1 斑块
    base = np.zeros((H, W, 3), dtype=np.float32)
    base[:, :, 0] = 118 + (n - 0.5) * 34
    base[:, :, 1] = 164 + (n - 0.5) * 36
    base[:, :, 2] = 88 + (n - 0.5) * 26
    speck = np.random.default_rng(3).normal(0, 3.0, (H, W, 1))
    base += speck
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")


def draw_forest(img, all_roads_px, node_px):
    draw = ImageDraw.Draw(img)
    count = 0
    tries = 0
    while count < 520 and tries < 12000:
        tries += 1
        x = RNG.uniform(20, W - 20)
        y = RNG.uniform(20, H - 20)
        d_road = min(dist_point_polyline((x, y), pts) for pts in all_roads_px)
        if d_road < W * 0.052:
            continue
        d_node = min(math.hypot(x - nx, y - ny) for nx, ny in node_px)
        if d_node < W * 0.085:
            continue
        # 树冠簇
        r0 = RNG.randint(18, 34)
        for _ in range(RNG.randint(2, 4)):
            ox, oy = RNG.randint(-r0 // 2, r0 // 2), RNG.randint(-r0 // 2, r0 // 2)
            r = RNG.randint(r0 // 2, r0)
            shade = RNG.randint(-12, 14)
            draw.ellipse((x + ox - r + 4, y + oy - r + 5, x + ox + r + 4, y + oy + r + 5), fill=(52, 86, 42))
            draw.ellipse((x + ox - r, y + oy - r, x + ox + r, y + oy + r),
                         fill=(74 + shade, 116 + shade, 60 + shade // 2))
            draw.ellipse((x + ox - r * 0.55, y + oy - r * 0.6, x + ox + r * 0.3, y + oy + r * 0.2),
                         fill=(96 + shade, 138 + shade, 74))
        count += 1


def draw_river(img, river_px):
    draw = ImageDraw.Draw(img)
    draw.line(river_px, fill=(164, 150, 112), width=104, joint="curve")   # 河岸沙色
    draw.line(river_px, fill=(74, 128, 168), width=88, joint="curve")     # 水体
    draw.line(river_px, fill=(94, 150, 190), width=64, joint="curve")
    for i in range(0, len(river_px) - 2, 5):
        x, y = river_px[i]
        draw.line((x - 14, y + RNG.uniform(-18, 18), x + 14, y + RNG.uniform(-18, 18)),
                  fill=(148, 198, 226), width=3)


def draw_road(img, road):
    pts = poly_points(road)
    w = max(18, round(road.width * W * 1.9))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.line(pts, fill=(112, 92, 62, 255), width=w + 10, joint="curve")
    d.line(pts, fill=(196, 168, 118, 255), width=w, joint="curve")
    # 车辙细线
    for off in (-w // 5, w // 5):
        shifted = [(x + off, y) for x, y in pts]
        d.line(shifted, fill=(172, 144, 98, 140), width=3, joint="curve")
    img.paste(layer, (0, 0), layer)


def draw_bridge(img, road):
    pts = poly_points(road)
    # 桥的位置取该路段中间的 waypoint 或折线中点
    wp = road.waypoints
    center = to_px(wp[0]) if wp else ((pts[0][0] + pts[-1][0]) / 2, (pts[0][1] + pts[-1][1]) / 2)
    # 方向取桥位相邻道路段
    near = min(range(len(pts)), key=lambda i: math.hypot(pts[i][0] - center[0], pts[i][1] - center[1]))
    i0, i1 = max(0, near - 1), min(len(pts) - 1, near + 1)
    ang = math.degrees(math.atan2(pts[i1][1] - pts[i0][1], pts[i1][0] - pts[i0][0]))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    length = max(110, round(road.width * W * 9))
    width = max(40, round(road.width * W * 2.4))
    draw_rotated_box(d, center, length + 12, width + 14, ang, (92, 62, 36), (60, 38, 22), 2)
    # 木板
    steps = 12
    for k in range(steps):
        t = (k + 0.5) / steps - 0.5
        rad = math.radians(ang)
        bx = center[0] + math.cos(rad) * t * length
        by = center[1] + math.sin(rad) * t * length
        draw_rotated_box(d, (bx, by), length / steps - 3, width, ang, (178 + (k % 3) * 8, 132, 78), (110, 76, 42), 1)
    # 两侧栏杆
    rad = math.radians(ang)
    nx, ny = -math.sin(rad), math.cos(rad)
    for side in (-1, 1):
        ox, oy = nx * (width / 2 + 4) * side, ny * (width / 2 + 4) * side
        draw_rotated_box(d, (center[0] + ox, center[1] + oy), length + 16, 6, ang, (120, 84, 48))
    img.paste(layer, (0, 0), layer)


def draw_node_pad(img, pos):
    cx, cy = to_px(pos)
    r = W * 0.068
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.ellipse((cx - r + 4, cy - r * 0.72 + 6, cx + r + 4, cy + r * 0.72 + 6), fill=(70, 96, 50, 90))
    d.ellipse((cx - r, cy - r * 0.72, cx + r, cy + r * 0.72), fill=(186, 178, 132, 255), outline=(150, 136, 96, 255), width=3)
    d.ellipse((cx - r * 0.86, cy - r * 0.60, cx + r * 0.86, cy + r * 0.60), fill=(166, 192, 118, 255))
    img.paste(layer, (0, 0), layer)


def main() -> None:
    img = build_grass()
    all_roads_px = [poly_points(r) for r in LEVEL_META.roads]
    node_px = [to_px(m.pos) for m in LEVEL_META.nodes.values()]
    draw_forest(img, all_roads_px, node_px)

    # 河道：穿过三座桥所在的路段中点，自然蜿蜒
    bridge_roads = [r for r in LEVEL_META.roads if r.surface == "bridge"]
    centers = [to_px(r.waypoints[0]) for r in bridge_roads]
    centers.sort(key=lambda p: p[0])
    river_ctrl = [(W * 0.06, H * 0.30), (centers[0][0], centers[0][1]), (centers[1][0], centers[1][1]),
                  (centers[2][0], centers[2][1]), (W * 0.95, H * 0.70)]
    river_px = smooth_curve(river_ctrl, 20)
    draw_river(img, river_px)

    # 非桥路段若跨过河流，自动补为木桥，避免土路水上漂
    auto_bridge = []
    for r in LEVEL_META.roads:
        if r.surface == "bridge":
            continue
        pts = poly_points(r)
        # 粗粒度检测线段与河道交点
        for i in range(len(pts) - 1):
            for k in range(0, len(river_px) - 4, 4):
                if segments_cross(pts[i], pts[i + 1], river_px[k], river_px[k + 4]):
                    cx = (pts[i][0] + pts[i + 1][0]) / 2
                    cy = (pts[i][1] + pts[i + 1][1]) / 2
                    auto_bridge.append((r, (cx, cy)))
                    break
            else:
                continue
            break

    for r in LEVEL_META.roads:
        draw_road(img, r)
    for r in bridge_roads:
        draw_bridge(img, r)
    for r, pt in auto_bridge:
        draw_bridge_at(img, r, pt)

    for pos in [m.pos for m in LEVEL_META.nodes.values()]:
        draw_node_pad(img, pos)

    out = ROOT / "assets" / "sprites" / "map_bg.jpg"
    img.save(out, quality=92, optimize=True)
    print(f"map drawn -> {out} ({img.size}), bridges={len(bridge_roads) + len(auto_bridge)}")


def draw_bridge_at(img, road, center):
    from dataclasses import replace
    r = replace(road, waypoints=[(center[0] / W, center[1] / H)])
    draw_bridge(img, r)


def segments_cross(a, b, c, d):
    def ccw(p, q, r):
        return (r[0] - p[0]) * (q[1] - p[1]) - (q[0] - p[0]) * (r[1] - p[1])
    return (ccw(a, b, c) * ccw(a, b, d) < 0) and (ccw(c, d, a) * ccw(c, d, b) < 0)


if __name__ == "__main__":
    main()
