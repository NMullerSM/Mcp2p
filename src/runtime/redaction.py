"""Ocultar claves, tokens y contraseñas antes de guardar texto en informes de diagnóstico (v2.0.2)."""

from __future__ import annotations

import re

_SECRET_WORD = r"(?:api[-_]?key|token|secret|passw(?:or)?d|pass|authorization|cookie|credential)"
_REDACTIONS = (
    # `Nombre-Clave: valor`, `CLAVE=valor`, `--token=valor`
    (re.compile(rf"(?i)([\w-]*{_SECRET_WORD}[\w-]*\s*[:=]\s*)(?:bearer\s+)?\S+"), r"\1<oculto>"),
    # `--token valor`
    (re.compile(rf"(?i)(--?[\w-]*{_SECRET_WORD}[\w-]*\s+)(?!-)\S+"), r"\1<oculto>"),
    # `Bearer valor`
    (re.compile(r"(?i)(bearer\s+)\S+"), r"\1<oculto>"),
    # claves con forma conocida, estén donde estén
    (re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AIza[0-9A-Za-z_-]{20,})"), "<oculto>"),
)


def redact_text(text: str) -> str:
    """Quita claves, tokens y contraseñas de una línea de comando antes de guardarla en un informe."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text
