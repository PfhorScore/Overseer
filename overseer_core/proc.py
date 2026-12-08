"""Cheap, cached process snapshots. The only OS-specific data the core needs.

One snapshot per collection pass, mirroring upstream's `collecting()` scope:
every detector in a pass sees the same process table, so nothing re-walks it.
"""

import os
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

try:
    import psutil
except ImportError:  # pragma: no cover - only when run outside the venv
    psutil = None  # type: ignore[assignment]

_NOISE_NAMES = {
    "hermes gateway",
    "hermes dashboard",
    "opencode serve",
}


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    ppid: int
    name: str
    cmdline: str
    create_time: float
    cwd: str
    tty: str

    def age(self, now: Optional[float] = None) -> float:
        return max(0.0, (now or time.time()) - self.create_time)


class ProcessSnapshot:
    """One immutable view of the process table for a single collection pass."""

    def __init__(self, processes: List[ProcInfo], collected_at: float):
        self.processes = processes
        self.collected_at = collected_at
        self._by_pid: Dict[int, ProcInfo] = {p.pid: p for p in processes}

    def get(self, pid: int) -> Optional[ProcInfo]:
        return self._by_pid.get(pid)

    def candidates(self, *needles: str) -> List[ProcInfo]:
        """Return processes whose name/cmdline contains any needle, excluding noise."""
        out = []
        for proc in self.processes:
            hay = proc.name + " " + proc.cmdline
            if not any(n in hay for n in needles):
                continue
            if any(n in hay for n in _NOISE_NAMES):
                continue
            out.append(proc)
        return out


def _safe(fn, default):
    try:
        return fn()
    except (psutil.Error, OSError, RuntimeError):
        return default


def take_snapshot() -> ProcessSnapshot:
    """Walk the process table once. Reads cmdline/cwd only for agent-like names."""
    if psutil is None:
        return ProcessSnapshot([], time.time())

    procs: List[ProcInfo] = []
    interesting = ("hermes", "opencode", "codex", "claude", "python", "node")
    for entry in psutil.process_iter(attrs=["pid", "ppid", "name", "create_time"]):
        info = entry.info
        name = info.get("name") or ""
        if not any(n in name.lower() for n in interesting):
            continue
        pid = info.get("pid")
        if not pid:
            continue
        proc = entry  # keep the psutil.Process handle for the extra reads below
        cmdline = _safe(lambda: " ".join(proc.cmdline()), "")
        cwd = _safe(lambda: proc.cwd(), "")
        tty = _safe(lambda: proc.terminal() or "", "")
        procs.append(
            ProcInfo(
                pid=pid,
                ppid=info.get("ppid") or 0,
                name=name,
                cmdline=cmdline,
                create_time=info.get("create_time") or 0.0,
                cwd=cwd,
                tty=tty,
            )
        )
    return ProcessSnapshot(procs, time.time())


def is_alive(pid: int, create_time: float, tolerance: float = 1.0) -> bool:
    """PID-reuse-safe liveness check, equivalent to upstream's procStart guard."""
    if psutil is None or not pid or not create_time:
        return False
    current = _safe(lambda: psutil.Process(pid).create_time(), 0.0)
    return bool(current) and abs(current - create_time) < tolerance
