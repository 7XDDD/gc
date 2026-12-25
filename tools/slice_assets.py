"""把资料库里的三张拼版素材切成独立透明 PNG 切片，并输出 manifest。

用法: python tools/slice_assets.py
输入: assets/Gemini_Generated_Image*.jpeg
输出: assets/sprites/{soldier,building}_*.png + assets/sprites/manifest.json
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw
import numpy as np
from scipy import ndimage

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
OUT = ASSETS / "sprites"
OUT.mkdir(parents=True, exist_ok=True)

SOLDIER_SHEET = ASSETS / "Gemini_Generated_Image.jpeg"
BUILDING_SHEET = ASSETS / "Gemini_Generated_Image (3).jpeg"
MAP_BG = ASSETS / "Gemini_Generated_Image (2).jpeg"

# 新建筑拼版带标题与行列标签，9 个建筑需按归一化框精确裁切（行=类型，列=等级）
BUILDING_BOXES: dict[tuple[int, int], tuple[float, float, float, float]] = {
    (row, level): (xs[0], ys[0], xs[1], ys[1])
    for row, ys in enumerate(((0.175, 0.375), (0.435, 0.665), (0.735, 0.960)))
    for level, xs in enumerate(((0.020, 0.320), (0.330, 0.630), (0.640, 0.980)), start=1)
}

FACTIONS = ("player", "enemy", "neutral")   # 行：蓝 / 红 / 灰
NODE_TYPES = ("normal", "economy", "strategic")  # 行：前哨 / 经济 / 要塞
POSES = ("idle_a", "idle_b", "march_a", "march_b", "march_c")  # 列：站姿与行军姿

manifest: dict = {"source": {}, "soldiers": {}, "buildings": {}}


def cut_cell(sheet: Image.Image, col: int, row: int, cols: int, rows: int,
             target_w: int, thresh: int, inset_x: int = 0, inset_y: int = 0,
             norm_box: tuple[float, float, float, float] | None = None) -> Image.Image:
    w, h = sheet.size
    if norm_box is not None:
        x0, y0, x1, y1 = norm_box
        cell = sheet.crop((round(x0 * w), round(y0 * h), round(x1 * w), round(y1 * h)))
    else:
        x0, y0 = round(col * w / cols), round(row * h / rows)
        x1, y1 = round((col + 1) * w / cols), round((row + 1) * h / rows)
        cell = sheet.crop((x0, y0, x1, y1))
    ratio = target_w / cell.width
    cell = cell.resize((target_w, round(cell.height * ratio)), Image.Resampling.LANCZOS).convert("RGBA")
    # 相邻格溢出的细条只出现在格子边缘，先裁掉安全边距
    if inset_x or inset_y:
        cell = cell.crop((inset_x, inset_y, cell.width - inset_x, cell.height - inset_y))
    # 从四角 flood-fill 去掉连通浅色底，保留建筑/角色内部的浅色高光
    for px in ((0, 0), (cell.width - 1, 0), (0, cell.height - 1), (cell.width - 1, cell.height - 1)):
        ImageDraw.floodfill(cell, px, (0, 0, 0, 0), thresh=thresh)
    # 只保留最大连通块，清掉相邻格溢出的细条/旗尖
    alpha = np.asarray(cell.getchannel("A"))
    labels, count = ndimage.label(alpha > 24, structure=np.array([[0, 1, 0], [1, 1, 1], [0, 1, 0]]))
    if count > 1:
        sizes = np.bincount(labels.ravel())
        sizes[0] = 0
        cell.putalpha(Image.fromarray(np.where(labels == sizes.argmax(), alpha, 0).astype(np.uint8)))
    bbox = cell.getchannel("A").getbbox()
    if bbox:
        pad = 4
        bbox = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
                min(cell.width, bbox[2] + pad), min(cell.height, bbox[3] + pad))
        cell = cell.crop(bbox)
    return cell


def main() -> None:
    bg = Image.open(MAP_BG)
    manifest["source"]["map_bg"] = {
        "file": MAP_BG.name, "size": list(bg.size), "aspect": "9:16",
    }
    # 地图底图另存便于 Web 加载
    bg.convert("RGB").save(OUT / "map_bg.jpg", quality=90, optimize=True)
    manifest["source"]["map_bg"]["sprite"] = "map_bg.jpg"

    soldier = Image.open(SOLDIER_SHEET)
    manifest["source"]["soldier_sheet"] = {"file": SOLDIER_SHEET.name, "size": list(soldier.size),
                                           "grid": [5, 3], "rows": list(FACTIONS), "cols": list(POSES)}
    for row, faction in enumerate(FACTIONS):
        for col, pose in enumerate(POSES):
            img = cut_cell(soldier, col, row, 5, 3, target_w=220, thresh=36)
            name = f"soldier_{faction}_{pose}.png"
            img.save(OUT / name, optimize=True)
            manifest["soldiers"][f"{faction}:{pose}"] = {"file": name, "size": list(img.size),
                                                         "cell": [col, row]}

    building = Image.open(BUILDING_SHEET)
    manifest["source"]["building_sheet"] = {"file": BUILDING_SHEET.name, "size": list(building.size),
                                            "grid": [3, 3], "rows": list(NODE_TYPES), "cols": [1, 2, 3]}
    for row, node_type in enumerate(NODE_TYPES):
        for level in (1, 2, 3):
            img = cut_cell(building, level - 1, row, 3, 3, target_w=280, thresh=34,
                           inset_x=6, inset_y=6, norm_box=BUILDING_BOXES[(row, level)])
            name = f"building_{node_type}_L{level}.png"
            img.save(OUT / name, optimize=True)
            manifest["buildings"][f"{node_type}:{level}"] = {"file": name, "size": list(img.size),
                                                             "cell": [level - 1, row],
                                                             "box": list(BUILDING_BOXES[(row, level)])}

    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"sliced {len(manifest['soldiers'])} soldiers, {len(manifest['buildings'])} buildings")
    print(f"map_bg -> {OUT / 'map_bg.jpg'}")


if __name__ == "__main__":
    main()
