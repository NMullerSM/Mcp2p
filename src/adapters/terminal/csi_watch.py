"""Vigilancia de secuencias de control con una cuenta enorme (v2.0.2, hipótesis del bloqueo de la ventana).

xterm 5.5.0 atiende `CSI n b` (repetir el último carácter) reservando `n` celdas y repitiendo `n` veces de forma
síncrona, sin tope: con `n` de cientos de millones la página queda bloqueada y su memoria crece sin parar (medido: 1e8 →
4,8 s y 400 MB). Aquí solo se detecta y se anota; no se modifica la salida del CLI.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List

BIG_CSI_MIN = 10_000  # una cuenta de 5 cifras ya es absurda para una pantalla (los colores y posiciones no pasan de unos cientos)
MAX_HITS = 5
_CTX_BEFORE = 24
_CTX_AFTER = 24
_CSI_RE = re.compile(r"\x1b\[([0-?]*)([ -/]*)([@-~])")
_NUMBER_RE = re.compile(r"\d+")


def escape_controls(text: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", lambda m: f"\\x{ord(m.group(0)):02x}", text)


def scan_big_csi(text: str, *, minimum: int = BIG_CSI_MIN, limit: int = MAX_HITS) -> List[Dict[str, Any]]:
    """Secuencias CSI con algún parámetro numérico ≥ `minimum`: `[{n, final, ctx}]` (a lo sumo `limit`)."""
    hits: List[Dict[str, Any]] = []
    if not text or "\x1b[" not in text:
        return hits
    for match in _CSI_RE.finditer(text):
        numbers = [int(x) for x in _NUMBER_RE.findall(match.group(1))]
        biggest = max(numbers) if numbers else 0
        if biggest < minimum:
            continue
        start = max(0, match.start() - _CTX_BEFORE)
        ctx = escape_controls(text[start : match.end() + _CTX_AFTER])
        hits.append({"n": biggest, "final": match.group(3), "ctx": ctx})
        if len(hits) >= limit:
            break
    return hits
