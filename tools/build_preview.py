"""生成自包含的关卡预览页：导出 level_meta + 引擎状态，注入模板。

用法: python tools/build_preview.py
产物: render/level_data.json, render/index.html
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from level_meta import build_level_state, export_meta

RENDER = ROOT / "render"


def main() -> None:
    state = build_level_state()
    data_path = RENDER / "level_data.json"
    export_meta(data_path, state)
    payload = json.dumps(json.loads(data_path.read_text(encoding="utf-8")), ensure_ascii=False)
    assets = {}
    for f in sorted((ROOT / "assets" / "sprites").iterdir()):
        if f.suffix.lower() in (".png", ".jpg", ".jpeg"):
            mime = "image/jpeg" if f.suffix.lower() in (".jpg", ".jpeg") else "image/png"
            b64 = base64.b64encode(f.read_bytes()).decode("ascii")
            assets[f"assets/sprites/{f.name}"] = f"data:{mime};base64,{b64}"
    template = (RENDER / "template.html").read_text(encoding="utf-8")
    for token, value in (("__LEVEL_DATA__", payload), ("__ASSETS__", json.dumps(assets))):
        if token not in template:
            raise ValueError(f"模板缺少 {token} 占位符")
        template = template.replace(token, value)
    out = (RENDER / "index.html")
    out.write_text(template, encoding="utf-8")
    print(f"wrote {data_path.relative_to(ROOT)}, {out.relative_to(ROOT)} ({len(assets)} assets)")


if __name__ == "__main__":
    main()
