"""The shared state model. No OS, GUI or agent-specific code lives here."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class State(str, Enum):
    BUSY = "busy"
    WAITING = "waiting"
    IDLE = "idle"


class Level(str, Enum):
    OK = "ok"
    WARN = "warn"
    LATE = "late"
    WAIT = "wait"
    BUSY = "busy"


@dataclass(frozen=True)
class FocusTarget:
    """How to raise a session. Resolved at click time by a platform adapter."""

    kind: str  # "url" | "app" | "tmux" | "pid"
    value: str
    bundle_id: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"kind": self.kind, "value": self.value}
        if self.bundle_id:
            out["bundle_id"] = self.bundle_id
        return out


@dataclass
class Row:
    key: str
    agent: str
    title: str
    state: State
    last_activity: float = 0.0
    context_tokens: int = 0
    cwd: str = ""
    branch: str = ""
    wait_since: Optional[float] = None
    error: Optional[str] = None
    error_at: Optional[float] = None
    focus: Optional[FocusTarget] = None
    source: str = ""
    harness: str = ""
    agent_kind: str = ""
    summary: str = ""  # Heuristic "what this session is doing now" (latest user task / active tool)
    active_tools: List[Dict[str, Any]] = field(default_factory=list)
    approved_actions: List[str] = field(default_factory=list)
    # Child sessions spawned by this one, e.g. OpenCode subagents. Each entry
    # is a compact dict so a platform adapter can render it without a second DB
    # query. Empty for harnesses without a reliable parent/child relationship.
    subagents: List[Dict[str, Any]] = field(default_factory=list)
    extra: Dict[str, Any] = field(default_factory=dict)

    def level(self, now: float, warn: float, limit: float) -> Level:
        if self.state is State.BUSY:
            return Level.BUSY
        if self.state is State.WAITING:
            return Level.WAIT
        age = max(0.0, now - self.last_activity) if self.last_activity else 0.0
        if age < warn:
            return Level.OK
        if age < limit:
            return Level.WARN
        return Level.LATE

    def to_dict(self, now: float, warn: float, limit: float) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "key": self.key,
            "agent": self.agent,
            "title": self.title,
            "summary": self.summary,
            "state": self.state.value,
            "level": self.level(now, warn, limit).value,
            "last_activity": self.last_activity,
            "age": round(max(0.0, now - self.last_activity)) if self.last_activity else None,
            "context_tokens": self.context_tokens,
            "cwd": self.cwd,
            "branch": self.branch,
            "wait_since": self.wait_since,
            "error": self.error,
            "error_at": self.error_at,
            "focus": self.focus.to_dict() if self.focus else None,
            "source": self.source,
            "harness": self.harness or self.agent,
            "agent_kind": self.agent_kind or self.agent,
            "active_tools": self.active_tools,
            "approved_actions": self.approved_actions,
            "subagents": self.subagents,
        }
        if self.extra:
            data["extra"] = self.extra
        return data


@dataclass
class Snapshot:
    rows: List[Row]
    collected_at: float
    warnings: List[str] = field(default_factory=list)

    def to_dict(self, warn: float = 240.0, limit: float = 300.0) -> Dict[str, Any]:
        return {
            "collected_at": self.collected_at,
            "thresholds": {"warn": warn, "limit": limit},
            "counts": {
                "busy": sum(1 for r in self.rows if r.state is State.BUSY),
                "waiting": sum(1 for r in self.rows if r.state is State.WAITING),
                "idle": sum(1 for r in self.rows if r.state is State.IDLE),
            },
            "warnings": self.warnings,
            "rows": [r.to_dict(self.collected_at, warn, limit) for r in self.rows],
        }
