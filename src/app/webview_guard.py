"""Guardián de recursos de la ventana web (v2.0.2).

El proceso que dibuja la interfaz (WebKitWebProcess, WebView2…) normalmente ocupa unos cientos de MB. Si crece sin
control deja a todo el equipo sin memoria y la propia aplicación no puede evitarlo desde dentro de la página.
Este módulo vigila ese proceso desde Python con tres niveles, sin gastar nada mientras todo va bien (una sola
lectura de memoria de un proceso cada pocos segundos):
  1. aviso previo: la memoria sube rápido o ya está a media altura → vigila de cerca (muestras más seguidas) y guarda
     una instantánea (pilas de Python, procesos, hilos del proceso web, estado de cada terminal, marcas recientes);
  2. corte (por defecto 1 GB o un salto brusco): informe completo y recarga de la vista para soltar la memoria
     (las terminales siguen vivas: viven en el backend);
  3. parada dura (por defecto 4 GB): si la memoria sigue creciendo pese al corte, mata el proceso web y recarga.
`arm()` (desde las marcas de actividad pesada: restaurar, abrir paneles) lo pone en vigilancia cercana al instante.

Sin dependencias de la ventana: la sonda de memoria y la acción son funciones inyectadas.
"""

from __future__ import annotations

import collections
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

logger = logging.getLogger("mcp2p.app.webview_guard")

ENV_MODE = "MCP2P_WEBVIEW_GUARD"  # reload (por defecto) | log | off
ENV_LIMIT_MB = "MCP2P_WEBVIEW_LIMIT_MB"
ENV_HARD_LIMIT_MB = "MCP2P_WEBVIEW_HARD_LIMIT_MB"
DEFAULT_LIMIT_MB = 1024.0  # la ventana normal ocupa ~200 MB; 2 GB llegó a dejar el equipo sin memoria
DEFAULT_SPIKE_MB = 400.0  # salto entre dos muestras que ya cuenta como desbordamiento
DEFAULT_HARD_LIMIT_MB = 4096.0  # parada dura: mata el proceso web si sigue creciendo pese al corte
DEFAULT_INTERVAL_S = 1.5  # muestreo tranquilo: una lectura de /proc de un solo proceso
DEFAULT_WATCH_INTERVAL_S = 0.25  # muestreo de vigilancia cercana
DEFAULT_WATCH_SLOPE_MB = 100.0  # subida dentro de la ventana de pendiente que dispara el aviso previo
DEFAULT_SLOPE_WINDOW_S = 3.0
DEFAULT_WATCH_FRACTION = 0.5  # a la mitad del límite ya se vigila de cerca
DEFAULT_WATCH_HOLD_S = 20.0
DEFAULT_PREALERT_COOLDOWN_S = 60.0
DEFAULT_HARD_COOLDOWN_S = 30.0
MAX_REPORT_FILES = 20
DEFAULT_PAGE_TIMEOUT_S = 1.5
DEFAULT_RELOAD_DELAY_S = 1.0
DEFAULT_URL_TIMEOUT_S = 1.0
DEFAULT_COOLDOWN_S = 120.0
HISTORY_SAMPLES = 40
_MODES = ("reload", "log", "off")
_WEB_PROCESS_MARKERS = ("webkitwebproc", "msedgewebview2", "webcontent")  # `comm` de Linux se trunca a 15 letras


class RpcStats:
    """Cuenta las llamadas del puente por método (y el texto de salida que devuelven) en una ventana móvil.

    Si la llamada se refiere a una terminal, `key` es su panel y permite desglosar el tráfico por terminal."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic, horizon_s: float = 120.0, max_events: int = 50_000):
        self._clock = clock
        self._horizon_s = float(horizon_s)
        self._events: Deque[Tuple[float, str, int, Optional[str], int]] = collections.deque(maxlen=max_events)
        self._lock = threading.Lock()

    def record(self, name: str, text_bytes: int = 0, key: Optional[str] = None, in_bytes: int = 0) -> None:
        now = self._clock()
        with self._lock:
            self._events.append((now, name, int(text_bytes), key, int(in_bytes)))
            cutoff = now - self._horizon_s
            while self._events and self._events[0][0] < cutoff:
                self._events.popleft()

    def top(self, window_s: float = 30.0, limit: int = 8) -> List[Dict[str, Any]]:
        cutoff = self._clock() - float(window_s)
        agg: Dict[str, List[int]] = {}
        with self._lock:
            for ts, name, nbytes, _key, _in in self._events:
                if ts >= cutoff:
                    row = agg.setdefault(name, [0, 0])
                    row[0] += 1
                    row[1] += nbytes
        rows = [
            {"method": n, "calls": c, "calls_per_s": round(c / window_s, 2), "text_kb": round(b / 1024, 1)}
            for n, (c, b) in agg.items()
        ]
        rows.sort(key=lambda r: (r["calls"], r["text_kb"]), reverse=True)
        return rows[:limit]

    def by_key(self, window_s: float = 30.0, limit: int = 12) -> List[Dict[str, Any]]:
        """Tráfico del puente por terminal (solo las llamadas que traen panel)."""
        cutoff = self._clock() - float(window_s)
        agg: Dict[str, Dict[str, Any]] = {}
        with self._lock:
            for ts, name, nbytes, key, in_bytes in self._events:
                if ts < cutoff or key is None:
                    continue
                row = agg.setdefault(key, {"calls": 0, "out_bytes": 0, "in_bytes": 0, "methods": {}})
                row["calls"] += 1
                row["out_bytes"] += nbytes
                row["in_bytes"] += in_bytes
                row["methods"][name] = row["methods"].get(name, 0) + 1
        rows = [
            {
                "key": key,
                "calls": r["calls"],
                "calls_per_s": round(r["calls"] / window_s, 2),
                "out_kb": round(r["out_bytes"] / 1024, 1),
                "in_bytes": r["in_bytes"],
                "methods": r["methods"],
            }
            for key, r in agg.items()
        ]
        rows.sort(key=lambda r: (r["calls"], r["out_kb"]), reverse=True)
        return rows[:limit]


RPC_STATS = RpcStats()


def result_text_bytes(result: Any) -> int:
    """Tamaño del texto de salida de una respuesta del puente (solo `text`); barato y sin serializar."""
    if isinstance(result, dict):
        text = result.get("text")
        if isinstance(text, str):
            return len(text)
    return 0


def _is_web_process(proc: Any) -> bool:
    return any(marker in proc.name().lower() for marker in _WEB_PROCESS_MARKERS)


class WebProcessProbe:
    """Memoria del proceso de ventana web más grande. Barato: guarda los procesos encontrados y solo relee su memoria
    (una lectura de /proc por proceso); vuelve a buscar entre los descendientes cada `rescan_s` o si uno desaparece."""

    def __init__(self, *, rescan_s: float = 30.0, clock: Callable[[], float] = time.monotonic) -> None:
        self._rescan_s = float(rescan_s)
        self._clock = clock
        self._procs: List[Any] = []
        self._scanned_at = float("-inf")
        self.pid: Optional[int] = None

    def _scan(self) -> None:
        import psutil

        found: List[Any] = []
        for child in psutil.Process().children(recursive=True):
            try:
                if _is_web_process(child):
                    found.append(child)
            except (psutil.Error, OSError):
                continue
        self._procs = found
        self._scanned_at = self._clock()

    def rss_mb(self) -> float:
        import psutil

        if not self._procs or self._clock() - self._scanned_at > self._rescan_s:
            self._scan()
        best, best_pid, lost = 0, None, False
        for proc in self._procs:
            try:
                rss = proc.memory_info().rss
            except (psutil.Error, OSError):
                lost = True
                continue
            if rss > best:
                best, best_pid = rss, proc.pid
        if lost:
            self._scanned_at = float("-inf")  # un proceso web murió o se recreó: rebuscar en la próxima muestra
        self.pid = best_pid
        return best / float(2**20)

    def kill(self) -> Optional[int]:
        """Mata el proceso web más grande; devuelve su pid (None si no hay)."""
        import psutil

        pid = self.pid
        if pid is None:
            self.rss_mb()
            pid = self.pid
        if pid is None:
            return None
        try:
            psutil.Process(pid).kill()
        except (psutil.Error, OSError):
            return None
        return pid


def default_webview_rss_mb() -> float:
    """RSS (MB) del proceso de ventana web más grande entre los descendientes de esta aplicación (0 si no hay)."""
    return WebProcessProbe().rss_mb()


def mode_from_env(environ: Optional[Dict[str, str]] = None) -> str:
    raw = ((environ if environ is not None else os.environ).get(ENV_MODE) or "reload").strip().lower()
    return raw if raw in _MODES else "reload"


def limit_from_env(environ: Optional[Dict[str, str]] = None) -> float:
    try:
        value = float((environ if environ is not None else os.environ).get(ENV_LIMIT_MB) or DEFAULT_LIMIT_MB)
    except ValueError:
        return DEFAULT_LIMIT_MB
    return value if value >= 256 else DEFAULT_LIMIT_MB


def hard_limit_from_env(environ: Optional[Dict[str, str]] = None) -> float:
    try:
        value = float((environ if environ is not None else os.environ).get(ENV_HARD_LIMIT_MB) or DEFAULT_HARD_LIMIT_MB)
    except ValueError:
        return DEFAULT_HARD_LIMIT_MB
    return value if value >= 1024 else DEFAULT_HARD_LIMIT_MB


def write_report(
    report: Dict[str, Any], directory: Path, *, prefix: str = "webview_runaway", keep: int = MAX_REPORT_FILES
) -> Optional[Path]:
    """Guarda el informe como JSON legible en `directory` y conserva solo los `keep` más recientes de ese tipo."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc)
        stamp = now.strftime("%Y%m%dT%H%M%S") + f"{now.microsecond:06d}Z"
        path = directory / f"{prefix}_{stamp}.json"
        path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    except OSError as exc:
        logger.warning("No se pudo guardar el informe del guardián de la ventana: %s", exc)
        return None
    try:
        old = sorted(
            (p for p in directory.glob(f"{prefix}_*.json") if not p.name.endswith(".page_trail.json")),
            key=lambda p: p.stat().st_mtime,
        )
        for stale in old[: max(0, len(old) - int(keep))]:
            stale.unlink(missing_ok=True)
    except OSError:
        pass
    return path


class WebviewResourceGuard:
    def __init__(
        self,
        *,
        probe_mb: Callable[[], float],
        on_trip: Callable[[Dict[str, Any]], None],
        stats: Optional[RpcStats] = None,
        mode: str = "reload",
        limit_mb: float = DEFAULT_LIMIT_MB,
        spike_mb: float = DEFAULT_SPIKE_MB,
        interval_s: float = DEFAULT_INTERVAL_S,
        calm_interval_s: Optional[float] = None,
        watch_interval_s: float = DEFAULT_WATCH_INTERVAL_S,
        watch_slope_mb: float = DEFAULT_WATCH_SLOPE_MB,
        slope_window_s: float = DEFAULT_SLOPE_WINDOW_S,
        watch_fraction: float = DEFAULT_WATCH_FRACTION,
        watch_hold_s: float = DEFAULT_WATCH_HOLD_S,
        hard_limit_mb: float = DEFAULT_HARD_LIMIT_MB,
        cooldown_s: float = DEFAULT_COOLDOWN_S,
        prealert_cooldown_s: float = DEFAULT_PREALERT_COOLDOWN_S,
        hard_cooldown_s: float = DEFAULT_HARD_COOLDOWN_S,
        on_prealert: Optional[Callable[[Dict[str, Any]], None]] = None,
        hard_action: Optional[Callable[[Dict[str, Any]], None]] = None,
        snapshot: Optional[Callable[[Optional[Dict[str, Any]]], Dict[str, Any]]] = None,
        baseline_provider: Optional[Callable[[], Any]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._probe_mb = probe_mb
        self._on_trip = on_trip
        self._on_prealert = on_prealert
        self._hard_action = hard_action
        self._snapshot = snapshot
        self._baseline_provider = baseline_provider
        self._stats = stats or RPC_STATS
        self._mode = mode if mode in _MODES else "reload"
        self._limit_mb = float(limit_mb)
        self._spike_mb = float(spike_mb)
        self._hard_limit_mb = float(hard_limit_mb)
        self.calm_interval_s = float(calm_interval_s if calm_interval_s is not None else interval_s)
        self.watch_interval_s = float(watch_interval_s)
        self._watch_slope_mb = float(watch_slope_mb)
        self._slope_window_s = float(slope_window_s)
        self._watch_mb = self._limit_mb * float(watch_fraction)
        self._watch_hold_s = float(watch_hold_s)
        self._cooldown_s = float(cooldown_s)
        self._prealert_cooldown_s = float(prealert_cooldown_s)
        self._hard_cooldown_s = float(hard_cooldown_s)
        self._clock = clock
        self._history: Deque[float] = collections.deque(maxlen=HISTORY_SAMPLES)
        self._samples: Deque[Tuple[float, float]] = collections.deque(maxlen=64)
        self._last_trip: Optional[float] = None
        self._last_prealert_at: Optional[float] = None
        self._last_hard: Optional[float] = None
        self._last_prealert: Optional[Dict[str, Any]] = None
        self._last_mb = 0.0
        self._state = "calm"
        self._watch_until = 0.0
        self._baseline: Optional[Dict[str, Any]] = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def state(self) -> str:
        return self._state

    @property
    def current_interval_s(self) -> float:
        return self.watch_interval_s if self._state == "watch" else self.calm_interval_s

    # -- vigilancia cercana -------------------------------------------------------------------------------------------

    def _enter_watch(self, now: float, hold_s: Optional[float] = None) -> None:
        self._watch_until = max(self._watch_until, now + (self._watch_hold_s if hold_s is None else float(hold_s)))
        if self._state != "watch":
            self._state = "watch"
            baseline: Dict[str, Any] = {"at": now, "rss_mb": round(self._last_mb, 1), "thread_cpu": None}
            if self._baseline_provider is not None:
                try:
                    baseline["thread_cpu"] = self._baseline_provider()
                except Exception:
                    pass
            self._baseline = baseline

    def arm(self, reason: str = "", hold_s: Optional[float] = None) -> None:
        """Una actividad pesada empieza (restaurar, abrir paneles): vigilar de cerca durante un rato y despertar al hilo."""
        if self._mode == "off":
            return
        self._enter_watch(self._clock(), hold_s)
        self._wake.set()

    def _slope_mb(self, now: float, mb: float) -> float:
        floor = min((m for t, m in self._samples if t >= now - self._slope_window_s), default=mb)
        return mb - floor

    # -- una muestra --------------------------------------------------------------------------------------------------

    def sample_once(self) -> Optional[Dict[str, Any]]:
        """Toma una muestra; devuelve el informe si disparó el corte o la parada dura (el aviso previo va a `on_prealert`)."""
        try:
            mb = float(self._probe_mb())
        except Exception:
            return None
        now = self._clock()
        previous = self._history[-1] if self._history else None
        self._history.append(round(mb, 1))
        self._samples.append((now, mb))
        self._last_mb = mb
        jump = round(mb - previous, 1) if previous is not None else 0.0
        slope = self._slope_mb(now, mb)

        climbing = mb >= self._watch_mb or slope >= self._watch_slope_mb
        if climbing:
            self._enter_watch(now)
        elif self._state == "watch" and now >= self._watch_until:
            self._state = "calm"
            self._baseline = None
        if climbing:
            self._maybe_prealert(now, mb, jump, slope)

        if mb >= self._hard_limit_mb:
            if self._last_hard is not None and now - self._last_hard < self._hard_cooldown_s:
                return None
            self._last_hard = now
            return self._fire(now, mb, jump, "hard", "hard")

        reason = "limit" if mb > self._limit_mb else ("spike" if jump >= self._spike_mb else "")
        if not reason:
            return None
        if self._last_trip is not None and now - self._last_trip < self._cooldown_s:
            return None
        self._last_trip = now
        return self._fire(now, mb, jump, "trip", reason)

    def _base_report(self, mb: float, jump: float, kind: str, reason: str) -> Dict[str, Any]:
        report: Dict[str, Any] = {
            "at": datetime.now(timezone.utc).isoformat(),
            "kind": kind,
            "reason": reason,
            "rss_mb": round(mb, 1),
            "jump_mb": jump,
            "limit_mb": self._limit_mb,
            "hard_limit_mb": self._hard_limit_mb,
            "action": self._mode,
            "history_mb": list(self._history),
            "interval_s": self.current_interval_s,
            "rpc_top_30s": self._stats.top(30.0),
        }
        if self._snapshot is not None:
            try:
                report["snapshot"] = self._snapshot(self._baseline)
            except Exception as exc:
                report["snapshot"] = {"error": f"{type(exc).__name__}: {exc}"}
        return report

    def _maybe_prealert(self, now: float, mb: float, jump: float, slope: float) -> None:
        if self._mode == "off":
            return
        if self._last_prealert_at is not None and now - self._last_prealert_at < self._prealert_cooldown_s:
            return
        self._last_prealert_at = now
        reason = "level" if mb >= self._watch_mb else "slope"
        report = self._base_report(mb, jump, "prealert", reason)
        report["slope_mb"] = round(slope, 1)
        self._last_prealert = report
        logger.warning(
            "Aviso previo de la ventana web: %.0f MB (%s, +%.0f MB en %.0f s). Vigilancia cercana activada.",
            mb, reason, slope, self._slope_window_s,
        )
        if self._on_prealert is not None:
            try:
                self._on_prealert(report)
            except Exception as exc:
                logger.warning("El aviso previo del guardián falló: %s", exc)

    def _fire(self, now: float, mb: float, jump: float, kind: str, reason: str) -> Dict[str, Any]:
        report = self._base_report(mb, jump, kind, reason)
        if self._last_prealert is not None:
            report["prealert"] = {k: v for k, v in self._last_prealert.items() if k != "snapshot"}
            report["prealert"]["snapshot"] = self._last_prealert.get("snapshot")
        logger.warning(
            "La ventana web ocupa %.0f MB (%s, salto %.0f MB; límite %.0f MB, parada dura %.0f MB); acción: %s. "
            "Llamadas del puente más frecuentes: %s",
            mb, reason, jump, self._limit_mb, self._hard_limit_mb, self._mode, report["rpc_top_30s"][:3],
        )
        action = self._hard_action if (kind == "hard" and self._mode == "reload" and self._hard_action) else self._on_trip
        try:
            action(report)
        except Exception as exc:
            logger.warning("La acción del guardián de la ventana falló: %s", exc)
        return report

    # -- hilo ---------------------------------------------------------------------------------------------------------

    def start(self) -> None:
        if self._mode == "off" or self._thread is not None:
            return
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(target=self._loop, name="webview-guard", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(self.current_interval_s)
            if self._stop.is_set():
                break
            self._wake.clear()
            self.sample_once()


def _page_diagnostics(window: Any, timeout_s: float) -> Optional[Dict[str, Any]]:
    """Pide a la página su diagnóstico (`window.__mcp2pDiag`) con tiempo máximo: si está desbocada puede no responder."""
    box: Dict[str, Any] = {}

    def _ask() -> None:
        try:
            raw = window.evaluate_js("JSON.stringify(typeof window.__mcp2pDiag === 'function' ? window.__mcp2pDiag() : null)")
            box["value"] = json.loads(raw) if isinstance(raw, str) else raw
        except Exception as exc:  # la página ya no responde o el puente falló
            box["error"] = str(exc)

    thread = threading.Thread(target=_ask, name="webview-guard-page-diag", daemon=True)
    thread.start()
    thread.join(timeout_s)
    value = box.get("value")
    return value if isinstance(value, dict) else None


def default_snapshot_provider(
    probe: WebProcessProbe,
    panes_provider: Optional[Callable[[], List[Dict[str, Any]]]],
    stats: Optional[RpcStats] = None,
) -> Callable[[Optional[Dict[str, Any]]], Dict[str, Any]]:
    from src.app.guard_snapshot import build_snapshot

    rpc = stats or RPC_STATS

    def provide(baseline: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        thread_cpu = baseline.get("thread_cpu") if baseline else None
        out = build_snapshot(
            web_pid=probe.pid,
            panes_provider=panes_provider,
            rpc_by_key=lambda: rpc.by_key(30.0),
            baseline=thread_cpu,
        )
        if baseline:
            out["watch_since_rss_mb"] = baseline.get("rss_mb")
        return out

    return provide


def build_window_guard(
    window: Any,
    fallback_url: str,
    report_dir: Path,
    *,
    mode: Optional[str] = None,
    limit_mb: Optional[float] = None,
    hard_limit_mb: Optional[float] = None,
    page_timeout_s: float = DEFAULT_PAGE_TIMEOUT_S,
    reload_delay_s: float = DEFAULT_RELOAD_DELAY_S,
    url_timeout_s: float = DEFAULT_URL_TIMEOUT_S,
    panes_provider: Optional[Callable[[], List[Dict[str, Any]]]] = None,
    snapshot_provider: Optional[Callable[[Optional[Dict[str, Any]]], Dict[str, Any]]] = None,
    kill_web_process: Optional[Callable[[], Optional[int]]] = None,
) -> WebviewResourceGuard:
    """Guardián para una ventana PyWebView.

    Aviso previo: guarda una instantánea (`webview_prealert_*.json`) y vigila de cerca, sin tocar la página.
    Corte: pide a la página su diagnóstico, guarda el informe y, en modo `reload`, deja la página en blanco (suelta al
    instante el DOM y el montón de JS desbocados) y la recarga un segundo después.
    Parada dura: guarda el informe, mata el proceso web (la página ya no responde) y la recarga.
    """
    from src.runtime import breadcrumbs

    chosen_mode = mode or mode_from_env()
    probe = WebProcessProbe()
    guard_ref: Dict[str, WebviewResourceGuard] = {}

    def current_target() -> str:
        # `get_current_url` espera al hilo gráfico: con la ventana desbocada puede no volver nunca. Nunca se espera más
        # de `url_timeout_s` y, sin respuesta, se usa la dirección de respaldo.
        box: Dict[str, Any] = {}

        def _ask() -> None:
            try:
                box["url"] = window.get_current_url()
            except Exception:
                box["url"] = None

        thread = threading.Thread(target=_ask, name="webview-guard-url", daemon=True)
        thread.start()
        thread.join(url_timeout_s)
        url = box.get("url")
        return url if isinstance(url, str) and url and url != "about:blank" else fallback_url

    def on_prealert(report: Dict[str, Any]) -> None:
        path = write_report(report, report_dir, prefix="webview_prealert")
        if path is not None:
            logger.warning("Aviso previo de la ventana web guardado en %s", path)

    def on_trip(report: Dict[str, Any]) -> None:
        report["page"] = _page_diagnostics(window, page_timeout_s)
        path = write_report(report, report_dir)
        if path is not None:
            logger.warning("Informe de la ventana web guardado en %s", path)
        if chosen_mode != "reload":
            return
        target = current_target()
        window.load_url("about:blank")
        threading.Timer(reload_delay_s, lambda: window.load_url(target)).start()

    def hard_action(report: Dict[str, Any]) -> None:
        # Lo primero es matar: no depende de la ventana ni de su hilo gráfico (que con el proceso web desbocado puede estar
        # bloqueado y retrasar la parada decenas de segundos). La dirección a recargar se pregunta después.
        killer = kill_web_process or probe.kill
        try:
            report["killed_pid"] = killer()
        except Exception as exc:
            report["killed_pid"] = None
            report["kill_error"] = f"{type(exc).__name__}: {exc}"
        path = write_report(report, report_dir)
        if path is not None:
            logger.warning("Parada dura de la ventana web (informe en %s)", path)
        target = current_target()
        threading.Timer(reload_delay_s, lambda: window.load_url(target)).start()

    snapshot = snapshot_provider or default_snapshot_provider(probe, panes_provider)

    def baseline_provider() -> Any:
        from src.app.guard_snapshot import web_thread_cpu

        return web_thread_cpu(probe.pid) if probe.pid else None

    guard = WebviewResourceGuard(
        probe_mb=probe.rss_mb,
        on_trip=on_trip,
        on_prealert=on_prealert,
        hard_action=hard_action,
        snapshot=snapshot,
        baseline_provider=baseline_provider,
        mode=chosen_mode,
        limit_mb=limit_mb if limit_mb is not None else limit_from_env(),
        hard_limit_mb=hard_limit_mb if hard_limit_mb is not None else hard_limit_from_env(),
    )
    guard_ref["guard"] = guard
    breadcrumbs.set_watch_hook(guard.arm)
    return guard
