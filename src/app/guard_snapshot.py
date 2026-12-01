"""Instantánea de diagnóstico para el guardián de la ventana (v2.0.2).

Se toma solo cuando el guardián lo pide (aviso previo, corte o parada dura): pilas de todos los hilos de Python, tabla
de procesos del árbol de MCP2P, detalle del proceso web (memoria y hilos más activos), estado de cada terminal y las
últimas marcas. Cada parte falla por separado: si una no se puede leer queda anotada en `errors` y el resto sale igual.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.runtime.breadcrumbs import BREADCRUMBS

_MAX_STACK_THREADS = 80
_PRIORITY_THREADS = ("MainThread", "pty-", "webview-guard", "cli-measure", "restore")
_MAX_CMD = 110
_HOT_THREADS = 8


def thread_stacks(max_frames: int = 18, max_threads: int = _MAX_STACK_THREADS) -> List[Dict[str, Any]]:
    """Pila de cada hilo de Python, con los hilos de terminales, restauración y medición primero."""
    names = {t.ident: t for t in threading.enumerate()}
    out: List[Dict[str, Any]] = []
    for ident, frame in sys._current_frames().items():
        thread = names.get(ident)
        frames = [
            f"{Path(fs.filename).name}:{fs.lineno} {fs.name}" for fs in traceback.extract_stack(frame)[-int(max_frames):]
        ]
        out.append(
            {
                "name": thread.name if thread else f"tid-{ident}",
                "daemon": bool(thread.daemon) if thread else None,
                "frames": frames,
            }
        )
    # Los hilos que interesan al guardián (terminales, restauración, medición) van primero y no se pierden por el tope.
    out.sort(key=lambda s: (0 if s["name"].startswith(_PRIORITY_THREADS) else 1, s["name"]))
    return out[: int(max_threads)]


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


def _short_cmd(proc: Any) -> str:
    try:
        parts = proc.cmdline()
    except Exception:
        return ""
    # Se oculta sobre la línea completa (un valor puede quedar fuera del recorte) y luego se acorta.
    text = redact_text(" ".join(parts))
    text = " ".join(text.split(" ")[:6])
    return text if len(text) <= _MAX_CMD else text[: _MAX_CMD - 1] + "…"


def process_table(root_pid: Optional[int] = None, limit: int = 25) -> Dict[str, Any]:
    """Procesos del árbol de MCP2P (el propio, sus terminales, CLIs y ventana web) ordenados por memoria."""
    import psutil

    root = psutil.Process(root_pid or os.getpid())
    procs = [root] + root.children(recursive=True)
    now = time.time()
    rows: List[Dict[str, Any]] = []
    total = 0.0
    for proc in procs:
        try:
            rss = proc.memory_info().rss / float(2**20)
            cpu = proc.cpu_times()
            rows.append(
                {
                    "pid": proc.pid,
                    "ppid": proc.ppid(),
                    "name": proc.name(),
                    "rss_mb": round(rss, 1),
                    "cpu_s": round(cpu.user + cpu.system, 1),
                    "age_s": round(now - proc.create_time(), 0),
                    "threads": proc.num_threads(),
                    "cmd": _short_cmd(proc),
                }
            )
            total += rss
        except Exception:
            continue
    rows.sort(key=lambda r: r["rss_mb"], reverse=True)
    return {"total_processes": len(rows), "total_rss_mb": round(total, 1), "top": rows[: int(limit)]}


def _thread_name(pid: int, tid: int) -> str:
    try:
        return Path(f"/proc/{pid}/task/{tid}/comm").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return f"tid-{tid}"


def web_thread_cpu(pid: int) -> Dict[int, Tuple[str, float]]:
    """CPU acumulada (s) por hilo del proceso: sirve de línea base para ver qué hilo trabaja después."""
    import psutil

    out: Dict[int, Tuple[str, float]] = {}
    try:
        for th in psutil.Process(pid).threads():
            out[th.id] = (_thread_name(pid, th.id), float(th.user_time + th.system_time))
    except Exception:
        return {}
    return out


def _read_kv_mb(path: str, keys: Tuple[str, ...]) -> Dict[str, float]:
    result: Dict[str, float] = {}
    try:
        for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, rest = line.partition(":")
            if key in keys:
                result[key] = round(float(rest.split()[0]) / 1024.0, 1)  # kB → MB
    except (OSError, ValueError, IndexError):
        pass
    return result


def web_process_detail(pid: int, baseline: Optional[Dict[int, Tuple[str, float]]]) -> Dict[str, Any]:
    """Memoria del proceso web y sus hilos más activos (desde `baseline` si hay; si no, CPU acumulada)."""
    import psutil

    try:
        proc = psutil.Process(pid)
        mem = proc.memory_info()
        current = web_thread_cpu(pid)
        hot: List[Dict[str, Any]] = []
        for tid, (name, cpu) in current.items():
            before = baseline.get(tid, (name, 0.0))[1] if baseline else 0.0
            hot.append({"tid": tid, "name": name, "cpu_s": round(max(0.0, cpu - before), 2), "total_cpu_s": round(cpu, 2)})
        hot.sort(key=lambda h: h["cpu_s"], reverse=True)
        detail: Dict[str, Any] = {
            "pid": pid,
            "name": proc.name(),
            "rss_mb": round(mem.rss / float(2**20), 1),
            "vms_mb": round(mem.vms / float(2**20), 1),
            "threads": proc.num_threads(),
            "hot_threads": hot[:_HOT_THREADS],
            "hot_threads_basis": "delta_desde_vigilancia" if baseline else "acumulada",
        }
        if sys.platform.startswith("linux"):
            detail["smaps_rollup_mb"] = _read_kv_mb(
                f"/proc/{pid}/smaps_rollup", ("Rss", "Pss", "Anonymous", "Private_Dirty", "Shared_Clean", "Swap")
            )
            detail["status_mb"] = _read_kv_mb(f"/proc/{pid}/status", ("VmRSS", "VmSwap", "VmData"))
        return detail
    except Exception as exc:
        return {"pid": pid, "error": f"{type(exc).__name__}: {exc}"}


def build_snapshot(
    *,
    web_pid: Optional[int],
    panes_provider: Optional[Callable[[], List[Dict[str, Any]]]],
    rpc_by_key: Optional[Callable[[], List[Dict[str, Any]]]],
    baseline: Optional[Dict[int, Tuple[str, float]]],
    root_pid: Optional[int] = None,
    breadcrumb_limit: int = 150,
) -> Dict[str, Any]:
    errors: Dict[str, str] = {}

    def part(name: str, fn: Callable[[], Any], default: Any) -> Any:
        try:
            return fn()
        except Exception as exc:
            errors[name] = f"{type(exc).__name__}: {exc}"
            return default

    panes: List[Dict[str, Any]] = part("panes", panes_provider, []) if panes_provider else []
    stacks = part("python_threads", thread_stacks, [])
    by_session = {str(p.get("session_id")): p.get("pane_id") for p in panes if p.get("session_id")}
    for entry in stacks:
        name = str(entry.get("name", ""))
        if name.startswith("pty-reader-"):
            pane = by_session.get(name[len("pty-reader-"):])
            if pane:
                entry["pane_id"] = pane
    out: Dict[str, Any] = {
        "python_threads": stacks,
        "processes": part("processes", lambda: process_table(root_pid), {}),
        "web": part("web", lambda: web_process_detail(web_pid, baseline), {}) if web_pid else {},
        "panes": panes,
        "rpc_by_pane": part("rpc_by_pane", rpc_by_key, []) if rpc_by_key else [],
        "breadcrumbs": BREADCRUMBS.recent(breadcrumb_limit),
    }
    if errors:
        out["errors"] = errors
    return out
