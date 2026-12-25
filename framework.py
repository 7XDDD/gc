"""节点占领策略沙盒 —— 核心框架契约（Framework Only）。

对应《核心逻辑沙盒框架（Framework Only）》。
只定义数据结构与固定结算管线，不含具体数值规则与 UI 依赖。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol


class Faction(str, Enum):
    NEUTRAL = "neutral"
    PLAYER = "player"
    ENEMY = "enemy"


class NodeType(str, Enum):
    NORMAL = "normal"       # 普通地块
    ECONOMY = "economy"     # 经济重镇
    STRATEGIC = "strategic" # 战略要地


class UpgradeInterruptPolicy(str, Enum):
    PAUSE = "pause"         # Demo 默认：暂停蓄力
    RESET = "reset"         # 清零蓄力


@dataclass(frozen=True)
class GameConfig:
    tick_dt: float = 0.1
    max_node_degree: int = 3
    dispatch_resource_ratio: float = 0.5
    troops_per_resource: int = 2
    upgrade_interrupt_policy: UpgradeInterruptPolicy = UpgradeInterruptPolicy.PAUSE
    victory_mode: str = "eliminate_enemies"  # 或 "timed_capture"
    time_limit_seconds: float | None = None
    target_capture_count: int | None = None


@dataclass
class Node:
    id: str
    owner: Faction
    node_type: NodeType
    level: int = 1
    resource: float = 0.0
    troops: float = 0.0
    upgrade_timer: float = 0.0
    neighbors: list[str] = field(default_factory=list)  # len <= config.max_node_degree


@dataclass
class MarchOrder:
    id: str
    owner: Faction
    source_id: str
    target_id: str
    troops: float
    resource_cargo: float
    progress: float = 0.0   # 0.0 -> 1.0
    speed: float = 0.25
    issued_tick: int = 0    # 发令 tick，用于途中遭遇战判定先发/后发


@dataclass
class Command:
    actor: Faction
    source_id: str
    target_id: str


@dataclass
class GameState:
    tick: int = 0
    elapsed_seconds: float = 0.0
    nodes: dict[str, Node] = field(default_factory=dict)
    marches: list[MarchOrder] = field(default_factory=list)
    pending_commands: list[Command] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    winner: Faction | None = None


class DecisionPolicy(Protocol):
    def decide(self, state: GameState, faction: Faction, config: GameConfig) -> list[Command]:
        ...


class SandboxEngine(ABC):
    def __init__(self, config: GameConfig) -> None:
        self.config = config

    def step(self, state: GameState, policies: dict[Faction, DecisionPolicy]) -> GameState:
        """固定结算管线：请勿打乱步骤顺序。"""
        if state.winner is not None:
            return state
        self._collect_commands(state, policies)
        self._dispatch_orders(state)
        self._grow_nodes(state)
        self._update_upgrade_timers(state)
        self._advance_marches(state)
        self._resolve_arrivals_fifo(state)
        self._check_victory(state)
        state.tick += 1
        state.elapsed_seconds += self.config.tick_dt
        return state

    @abstractmethod
    def _collect_commands(self, state: GameState, policies: dict[Faction, DecisionPolicy]) -> None: ...

    @abstractmethod
    def _dispatch_orders(self, state: GameState) -> None: ...

    @abstractmethod
    def _grow_nodes(self, state: GameState) -> None: ...

    @abstractmethod
    def _update_upgrade_timers(self, state: GameState) -> None: ...

    @abstractmethod
    def _advance_marches(self, state: GameState) -> None: ...

    @abstractmethod
    def _resolve_arrivals_fifo(self, state: GameState) -> None: ...

    @abstractmethod
    def _check_victory(self, state: GameState) -> None: ...
