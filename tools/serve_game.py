"""可交互手感原型服务：前端点击出兵，后端直接调用 engine.py 结算。

用法: python tools/serve_game.py [--port 8765]
浏览器打开: http://127.0.0.1:8765/
"""
from __future__ import annotations

import argparse
import json
import os
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import Command, DemoSandboxEngine, GameConfig, validate_graph
from framework import Faction, GameState, MarchOrder, Node, NodeType
from level_meta import LEVEL_META, build_level_state


class EnemyPolicy:
    """敌方自动策略：向最弱的非己方邻居出兵，给玩家对抗压力。"""

    def decide(self, state, faction, config):
        if faction != Faction.ENEMY:
            return []
        cmds = []
        for node in state.nodes.values():
            if node.owner != Faction.ENEMY or node.troops < 12:
                continue
            targets = [state.nodes[nb] for nb in node.neighbors
                       if state.nodes[nb].owner != Faction.ENEMY]
            if targets:
                weakest = min(targets, key=lambda n: n.troops)
                cmds.append(Command(faction, node.id, weakest.id))
        return cmds


class Session:
    def __init__(self):
        self.config = GameConfig()
        self.enemy_ai = True
        self.reset()

    def reset(self):
        self.engine = DemoSandboxEngine(self.config)
        self.state = build_level_state()
        self.state.events.append("关卡就绪：拖拽蓝色己方节点到相邻节点出兵")
        self.last_changes: list[dict] = []

    @staticmethod
    def _collect_changes(events: list[str]) -> list[dict]:
        """把 engine 的结算事件解析成结构化变化，供前端飘字/蓄力环使用（不改 engine.py）。"""
        out: list[dict] = []
        for ev in events:
            if "攻城成功" in ev:
                m = re.search(r"占领 '([^']+)'", ev)
                f = re.search(r"攻城成功 '\S+' (\w+) 占领", ev)
                if m:
                    out.append({"type": "capture", "node_id": m.group(1),
                                "faction": f.group(1) if f else None})
            elif "攻城失败" in ev:
                m = re.search(r"-> '([^']+)'", ev)
                if m:
                    out.append({"type": "loss", "node_id": m.group(1), "cargo": True})
            elif "升级至 Lv." in ev:
                m = re.search(r"节点 '([^']+)' 升级至 Lv\.(\d+)", ev)
                if m:
                    out.append({"type": "upgrade", "node_id": m.group(1), "level": int(m.group(2))})
            elif "途中遭遇" in ev:
                e = re.search(r"\[边 (\w+)->(\w+)\]", ev)
                if e:
                    out.append({"type": "encounter", "edge": [e.group(1), e.group(2)]})
        return out

    def step(self, ticks: int = 1):
        policies = {Faction.ENEMY: EnemyPolicy()} if self.enemy_ai else {}
        start = len(self.state.events)
        for _ in range(max(1, min(ticks, 20))):
            if self.state.winner is not None:
                break
            self.engine.step(self.state, policies)
        self.last_changes = self._collect_changes(self.state.events[start:])

    def command(self, source_id: str, target_id: str) -> str:
        node = self.state.nodes.get(source_id)
        if node is None or node.owner != Faction.PLAYER:
            return "只能从蓝色己方节点出兵"
        if target_id not in node.neighbors:
            return "目标不是相邻节点"
        self.engine.queue_command(self.state, Command(Faction.PLAYER, source_id, target_id))
        self.last_changes = []
        return "指令已入队"

    def restore(self, snap: dict) -> bool:
        """从云端存档快照恢复当前会话（仍走 engine 的图校验，保证拓扑合法）。"""
        try:
            nodes = {}
            for nid, n in snap["nodes"].items():
                nodes[nid] = Node(
                    id=nid, owner=Faction(n["owner"]),
                    node_type=NodeType(LEVEL_META.nodes[nid].node_type.value),
                    level=int(n["level"]), resource=float(n["resource"]),
                    troops=float(n["troops"]), upgrade_timer=float(n["upgrade_timer"]),
                    neighbors=list(n["neighbors"]),
                )
            validate_graph(nodes, self.config.max_node_degree)
            self.state = GameState(
                tick=int(snap.get("tick", 0)),
                elapsed_seconds=float(snap.get("elapsed", 0)),
                nodes=nodes,
                marches=[
                    MarchOrder(
                        id=m["id"], owner=Faction(m["owner"]),
                        source_id=m["from_id"], target_id=m["to_id"],
                        troops=float(m["troops"]), resource_cargo=float(m["cargo"]),
                        progress=float(m["progress"]),
                    )
                    for m in snap.get("marches", [])
                ],
                events=list(snap.get("events", []))[-40:],
                winner=Faction(snap["winner"]) if snap.get("winner") else None,
            )
            self.last_changes = []
            return True
        except (KeyError, TypeError, ValueError):
            return False

    def snapshot(self) -> dict:
        s = self.state
        return {
            "tick": s.tick,
            "elapsed": round(s.elapsed_seconds, 2),
            "winner": s.winner.value if s.winner else None,
            "enemy_ai": self.enemy_ai,
            "pending": len(s.pending_commands),
            "nodes": {
                nid: {
                    "id": nid, "owner": n.owner.value, "level": n.level,
                    "resource": round(n.resource, 2), "troops": round(n.troops, 2),
                    "upgrade_timer": round(n.upgrade_timer, 2),
                    "resource_cap": round(self.engine.resource_cap(n), 2),
                    "troops_cap": round(self.engine.troops_cap(n), 2),
                    "neighbors": list(n.neighbors),
                    "building_sprite": LEVEL_META.sprite_path(nid, n.level),
                }
                for nid, n in s.nodes.items()
            },
            "marches": [
                {
                    "id": m.id, "owner": m.owner.value, "from_id": m.source_id,
                    "to_id": m.target_id, "troops": round(m.troops, 2),
                    "cargo": round(m.resource_cargo, 2), "progress": round(m.progress, 4),
                }
                for m in s.marches
            ],
            "events": s.events[-40:],
            "changes": self.last_changes,
        }


SESSIONS: dict[str, Session] = {}


def get_session(sid: str) -> Session:
    """按 session id 隔离对局，避免多人分享链接时串局。"""
    if not sid or len(sid) > 64:
        sid = "default"
    if sid not in SESSIONS:
        SESSIONS[sid] = Session()
    return SESSIONS[sid]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    @property
    def session(self) -> Session:
        return get_session(self.headers.get("X-Session-Id", "default"))

    def _send(self, code: int, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj: dict, code: int = HTTPStatus.OK):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html", "/template"):
            self._send(HTTPStatus.OK, (ROOT / "render" / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/play":
            self._send(HTTPStatus.OK, (ROOT / "render" / "play.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json({"meta": LEVEL_META.to_dict(), "state": self.session.snapshot()})
        elif path.startswith("/assets/"):
            target = (ROOT / path.lstrip("/")).resolve()
            if not str(target).startswith(str((ROOT / "assets").resolve())) or not target.is_file():
                self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
                return
            ctype = "image/png" if target.suffix == ".png" else "image/jpeg"
            self._send(HTTPStatus.OK, target.read_bytes(), ctype)
        else:
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    def do_POST(self):
        path = urlparse(self.path).path
        data = self._body()
        if path == "/api/command":
            msg = self.session.command(data.get("source_id", ""), data.get("target_id", ""))
            self._json({"ok": msg.startswith("指令"), "message": msg, "state": self.session.snapshot()})
        elif path == "/api/step":
            self.session.step(int(data.get("ticks", 1)))
            self._json({"state": self.session.snapshot()})
        elif path == "/api/restore":
            ok = self.session.restore(data.get("state", {}))
            self._json({"ok": ok, "message": "已恢复云端存档" if ok else "存档数据不合法", "state": self.session.snapshot()})
        elif path == "/api/reset":
            self.session.reset()
            self._json({"state": self.session.snapshot()})
        elif path == "/api/ai":
            self.session.enemy_ai = bool(data.get("enabled", True))
            self._json({"state": self.session.snapshot()})
        else:
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()
    port = args.port or int(os.environ.get("PORT", "8765"))
    host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"game ready: http://{host}:{port}/", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
