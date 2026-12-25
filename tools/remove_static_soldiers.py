"""在原始 Gemini 地图底图上去掉静态士兵群：基于周边纹理移植（纹理拼接）而非平滑填色。

对每处士兵区域划成重叠小块，在周围干净草地/土路环带中挑选与当前块边界最吻合的来源块填入，
保留道路走向与草地颗粒感，避免 Laplace 平滑产生的色块痕迹。
原图保留不删；输出覆盖 assets/sprites/map_bg.jpg。

用法: python tools/remove_static_soldiers.py
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "Gemini_Generated_Image (2).jpeg"
OUT = ROOT / "assets" / "sprites" / "map_bg.jpg"

SOLDIER_BOXES = [
    (0.615, 0.142, 0.735, 0.205),
    (0.565, 0.280, 0.675, 0.348),
    (0.880, 0.268, 0.940, 0.368),
    (0.598, 0.392, 0.740, 0.462),
    (0.258, 0.526, 0.402, 0.608),
    (0.065, 0.636, 0.118, 0.732),
    (0.318, 0.656, 0.432, 0.728),
    (0.300, 0.820, 0.410, 0.892),
]

# 建筑区域（归一化），作为候选源时排除
BUILDING_BOXES = [
    (0.70, 0.02, 0.96, 0.18), (0.655, 0.205, 0.815, 0.315), (0.41, 0.31, 0.585, 0.41),
    (0.075, 0.435, 0.24, 0.545), (0.755, 0.44, 0.925, 0.545), (0.415, 0.57, 0.565, 0.675),
    (0.195, 0.675, 0.36, 0.79), (0.045, 0.80, 0.305, 0.965),
]

BLOCK = 32
STEP = 16


def overlaps(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def to_px(box, W, H):
    return (round(box[0] * W), round(box[1] * H), round(box[2] * W), round(box[3] * H))


def inpaint_texture(arr, x0, y0, x1, y1, forbidden, W, H, rng):
    pad = 140
    sx0, sy0 = max(0, x0 - pad), max(0, y0 - pad)
    sx1, sy1 = min(W, x1 + pad), min(H, y1 + pad)
    base = arr[sy0:sy1, sx0:sx1].copy()
    work = base.copy()
    Hp, Wp = work.shape[:2]

    # 候选左上角（在扩展源区域内枚举）
    candidates = []
    for ty in range(0, Hp - BLOCK, 8):
        for tx in range(0, Wp - BLOCK, 8):
            gx0, gy0, gx1, gy1 = sx0 + tx, sy0 + ty, sx0 + tx + BLOCK, sy0 + ty + BLOCK
            if overlaps((gx0, gy0, gx1, gy1), (x0, y0, x1, y1)):
                continue
            if any(overlaps((gx0, gy0, gx1, gy1), f) for f in forbidden):
                continue
            blk = work[ty:ty + BLOCK, tx:tx + BLOCK]
            # 排除水体（蓝色显著高）与过暗阴影
            if float(blk[..., 2].mean() - blk[..., 0].mean()) > 28 or float(blk.mean()) < 65:
                continue
            candidates.append((ty, tx))
    if not candidates:
        return arr
    cand_arr = np.stack([work[ty:ty + BLOCK, tx:tx + BLOCK].astype(np.float32) for ty, tx in candidates])

    weight = np.zeros((Hp, Wp), dtype=np.float32)
    accum = np.zeros((Hp, Wp, 3), dtype=np.float32)
    # 2D 线性羽化权重窗
    ramp = np.linspace(0.05, 1.0, STEP)
    wx = np.concatenate([ramp, np.full(BLOCK - 2 * STEP, 1.0), ramp[::-1]])
    w2d = np.outer(wx, wx)

    for by in range(y0 - sy0, y1 - sy0, STEP):
        for bx in range(x0 - sx0, x1 - sx0, STEP):
            # 目标块上方/左侧已拼接区域作为衔接参考
            bw0 = min(BLOCK, Wp - bx)
            ref_rows = work[max(0, by - 6):by, bx:bx + bw0]
            ref_l = work[by:by + min(BLOCK, Hp - by), max(0, bx - 6):bx]
            costs = np.zeros(len(candidates), dtype=np.float64)
            if ref_rows.size:
                c_rows = cand_arr[:, BLOCK - ref_rows.shape[0]:BLOCK, :ref_rows.shape[1], :]
                costs += np.mean((c_rows - ref_rows) ** 2, axis=(1, 2, 3))
            if ref_l.size:
                c_l = cand_arr[:, :ref_l.shape[0], BLOCK - ref_l.shape[1]:, :]
                costs += np.mean((c_l - ref_l) ** 2, axis=(1, 2, 3))
            if ref_rows.size == 0 and ref_l.size == 0:
                m = np.array([c.mean(axis=(0, 1)) for c in cand_arr])
                costs = np.mean((m - work[by, bx]) ** 2, axis=1)

            top_idx = np.argsort(costs)[:8]
            pick = int(rng.choice(top_idx))
            bh = min(BLOCK, Hp - by)
            bw = min(BLOCK, Wp - bx)
            w_sub = w2d[:bh, :bw]
            accum[by:by + bh, bx:bx + bw] += cand_arr[pick][:bh, :bw] * w_sub[..., None]
            weight[by:by + bh, bx:bx + bw] += w_sub
            # 把已拼接结果同步回 work，供后续相邻块参考
            done = weight[by:by + bh, bx:bx + bw] > 0
            sub_work = work[by:by + bh, bx:bx + bw]
            sub_acc = accum[by:by + bh, bx:bx + bw]
            sub_w = weight[by:by + bh, bx:bx + bw]
            sub_work[done] = sub_acc[done] / sub_w[done, None]

    safe_w = np.maximum(weight[..., None], 1e-6)
    filled_patch = accum / safe_w
    empty = weight <= 0
    filled_patch[empty] = base[empty].astype(np.float32)
    # 仅写回目标框内，并羽化边界
    local = np.zeros((Hp, Wp), dtype=np.float32)
    local[y0 - sy0:y1 - sy0, x0 - sx0:x1 - sx0] = 1.0
    m_img = Image.fromarray((local * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(5))
    m = np.asarray(m_img).astype(np.float32)[..., None] / 255.0
    res = arr.copy()
    blended = base.astype(np.float32) * (1 - m) + filled_patch * m
    res[sy0:sy1, sx0:sx1] = np.clip(blended, 0, 255).astype(np.uint8)
    return res


def main() -> None:
    im = Image.open(SRC).convert("RGB")
    W, H = im.size
    arr = np.asarray(im)
    forbidden = [to_px(b, W, H) for b in BUILDING_BOXES] + [to_px(b, W, H) for b in SOLDIER_BOXES]
    rng = np.random.default_rng(42)
    for nx0, ny0, nx1, ny1 in SOLDIER_BOXES:
        arr = inpaint_texture(arr, round(nx0 * W), round(ny0 * H), round(nx1 * W), round(ny1 * H), forbidden, W, H, rng)
    Image.fromarray(arr).save(OUT, quality=92, optimize=True)
    print(f"soldiers removed by texture quilting -> {OUT}")


if __name__ == "__main__":
    main()
