"""Agent collectors. Importing this package registers them with core.collect."""

from ..collect import register
from . import hermes, opencode, claude

register(hermes.collect_rows)
register(opencode.collect_rows)
register(claude.collect_rows)

__all__ = ["hermes", "opencode", "claude"]
