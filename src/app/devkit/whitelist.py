"""Lista blanca de funciones de `ApiBridge` que el puente de desarrollo deja llamar.

Es una lista BLANCA (solo lo enumerado o con prefijo de lectura) y ademas se descarta todo nombre con una palabra
sensible (secretos, remotos, borrados). Para ampliarla se añade el nombre a `ALLOWED_EXACT` a mano.
"""

from __future__ import annotations

import re
from typing import FrozenSet, Tuple

ALLOWED_PREFIXES: Tuple[str, ...] = ("get_", "list_", "is_")

ALLOWED_EXACT: FrozenSet[str] = frozenset({
    "pty_spawn_pane", "pty_write_input", "pty_poll_output", "pty_resize_pane", "pty_close_pane", "pty_pause_pane",
    "pty_get_matrix_status", "pty_list_cli_catalog", "pty_get_cli_measurements", "pty_get_pane_role",
    "pty_set_cli_path", "select_project", "run_system_diagnostics", "guardian_capture_snapshot",
})

# Palabras completas entre guiones bajos: «path» NO es «pat», pero «github_pat» si.
SENSITIVE = re.compile(
    r"(^|_)(pat|token|secret|key|credential|password|passphrase|signing|signaling|invite|push|delete|remove|reset|publish)(_|$)",
    re.IGNORECASE,
)


def is_bridge_method_allowed(name: str) -> bool:
    if not isinstance(name, str) or not name or name.startswith("_"):
        return False
    if SENSITIVE.search(name):
        return False
    return name.startswith(ALLOWED_PREFIXES) or name in ALLOWED_EXACT
