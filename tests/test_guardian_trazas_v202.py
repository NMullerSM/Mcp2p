"""Guardián con trazas (v2.0.2): marcas, instantánea por terminal y niveles reactivos (aviso previo, corte, parada dura)."""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from src.app import guard_snapshot as snap
from src.app.webview_guard import (
    DEFAULT_HARD_LIMIT_MB,
    RpcStats,
    WebviewResourceGuard,
    build_window_guard,
    hard_limit_from_env,
    write_report,
)
from src.runtime import breadcrumbs as bc


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


# -- marcas (breadcrumbs) -----------------------------------------------------------------------------------------------


def test_breadcrumbs_ring_is_bounded_and_keeps_the_newest() -> None:
    ring = bc.BreadcrumbRing(max_events=5)
    for i in range(12):
        ring.note("pty.poll", n=i)
    recent = ring.recent()
    assert [e["n"] for e in recent] == [7, 8, 9, 10, 11]
    assert recent[0]["kind"] == "pty.poll" and "t" in recent[0] and "thread" in recent[0]
    assert [e["n"] for e in ring.recent(2)] == [10, 11]


def test_breadcrumbs_never_raise_and_truncate_values() -> None:
    ring = bc.BreadcrumbRing(max_events=10)

    class Weird:
        def __repr__(self) -> str:
            raise RuntimeError("boom")

    ring.note("x", big="a" * 5000, weird=Weird(), nested={"a": 1}, num=3, flag=True, none=None)
    entry = ring.recent()[0]
    assert len(entry["big"]) <= 160 and entry["num"] == 3 and entry["flag"] is True and entry["none"] is None
    assert isinstance(entry["weird"], str)


def test_arm_watch_calls_the_hook_and_tolerates_none_or_failures() -> None:
    calls: List[str] = []
    bc.set_watch_hook(None)
    bc.arm_watch("sin hook")  # no-op
    bc.set_watch_hook(lambda reason, hold_s=None: calls.append(reason))
    bc.arm_watch("restore")
    bc.set_watch_hook(lambda reason, hold_s=None: 1 / 0)
    bc.arm_watch("falla")  # no propaga
    bc.set_watch_hook(None)
    assert calls == ["restore"]


# -- instantánea --------------------------------------------------------------------------------------------------------


def test_thread_stacks_include_named_threads_with_frames() -> None:
    stop = threading.Event()
    worker = threading.Thread(target=stop.wait, name="pty-reader-sess_abc", daemon=True)
    worker.start()
    try:
        stacks = snap.thread_stacks(max_frames=6)
        by_name = {s["name"]: s for s in stacks}
        assert "pty-reader-sess_abc" in by_name
        assert by_name["pty-reader-sess_abc"]["frames"], "la pila de un hilo bloqueado en wait() no puede estar vacía"
        assert all(len(s["frames"]) <= 6 for s in stacks)
    finally:
        stop.set()
        worker.join(timeout=1)


def test_process_table_lists_this_process_with_memory() -> None:
    table = snap.process_table(root_pid=os.getpid(), limit=5)
    assert table["total_processes"] >= 1 and table["total_rss_mb"] > 0
    assert table["top"][0]["pid"] == os.getpid() and table["top"][0]["rss_mb"] > 0
    assert len(table["top"]) <= 5


def test_web_process_detail_reports_memory_and_hot_threads_for_a_pid() -> None:
    detail = snap.web_process_detail(os.getpid(), baseline=None)
    assert detail["pid"] == os.getpid() and detail["rss_mb"] > 0 and detail["threads"] >= 1
    assert isinstance(detail["hot_threads"], list)
    # Con una línea base, los hilos se ordenan por CPU consumida desde ella.
    base = snap.web_thread_cpu(os.getpid())
    end = time.time() + 0.2
    while time.time() < end:
        pass
    delta = snap.web_process_detail(os.getpid(), baseline=base)
    assert delta["hot_threads"] and delta["hot_threads"][0]["cpu_s"] >= 0


def test_web_process_detail_of_a_missing_pid_is_an_error_not_an_exception() -> None:
    detail = snap.web_process_detail(2**30, baseline=None)
    assert detail.get("error")


def test_build_snapshot_collects_everything_and_survives_a_failing_provider() -> None:
    bc.BREADCRUMBS.clear()
    bc.crumb("restore.begin", project="p1")
    out = snap.build_snapshot(
        web_pid=os.getpid(),
        panes_provider=lambda: [{"pane_id": "pane_1", "session_id": "sess_abc"}],
        rpc_by_key=lambda: [{"key": "pane_1", "calls": 3}],
        baseline=None,
    )
    assert {"python_threads", "processes", "web", "panes", "rpc_by_pane", "breadcrumbs"} <= set(out)
    assert out["panes"][0]["pane_id"] == "pane_1"
    assert any(c["kind"] == "restore.begin" for c in out["breadcrumbs"])

    def boom() -> List[Dict[str, Any]]:
        raise RuntimeError("sin conector")

    broken = snap.build_snapshot(web_pid=None, panes_provider=boom, rpc_by_key=None, baseline=None)
    assert broken["panes"] == [] and "sin conector" in broken["errors"]["panes"]


def test_reader_thread_stacks_are_attributed_to_their_pane() -> None:
    stop = threading.Event()
    worker = threading.Thread(target=stop.wait, name="pty-reader-sess_xyz", daemon=True)
    worker.start()
    try:
        out = snap.build_snapshot(
            web_pid=None,
            panes_provider=lambda: [{"pane_id": "pane_3", "session_id": "sess_xyz"}],
            rpc_by_key=None,
            baseline=None,
        )
        reader = [t for t in out["python_threads"] if t["name"] == "pty-reader-sess_xyz"][0]
        assert reader["pane_id"] == "pane_3"
    finally:
        stop.set()
        worker.join(timeout=1)


# -- estadística del puente por terminal --------------------------------------------------------------------------------


def test_rpc_stats_break_down_by_pane_key() -> None:
    clock = _Clock()
    stats = RpcStats(clock=clock)
    stats.record("pty_poll_output", 100, key="pane_1")
    stats.record("pty_poll_output", 50, key="pane_1")
    stats.record("pty_write_input", 0, key="pane_2", in_bytes=7)
    stats.record("get_project_sync_pulse", 0)
    rows = {r["key"]: r for r in stats.by_key(30.0)}
    assert rows["pane_1"]["calls"] == 2 and rows["pane_1"]["out_kb"] == pytest.approx(0.1, abs=0.05)
    assert rows["pane_2"]["in_bytes"] == 7
    assert {r["key"] for r in stats.by_key(30.0)} == {"pane_1", "pane_2"}  # lo que no trae panel no entra en el desglose
    assert stats.top(30.0)[0]["method"] == "pty_poll_output"  # el desglose por método no cambia


# -- niveles del guardián -----------------------------------------------------------------------------------------------


def _guard(values: List[float], clock: _Clock, **kw: Any) -> WebviewResourceGuard:
    it = iter(values)
    return WebviewResourceGuard(
        probe_mb=lambda: next(it),
        on_trip=kw.pop("on_trip", lambda r: None),
        stats=RpcStats(clock=clock),
        limit_mb=kw.pop("limit_mb", 1000.0),
        clock=clock,
        **kw,
    )


def test_defaults_for_the_hard_stop() -> None:
    assert DEFAULT_HARD_LIMIT_MB == 4096.0
    assert hard_limit_from_env({"MCP2P_WEBVIEW_HARD_LIMIT_MB": "6000"}) == 6000.0
    assert hard_limit_from_env({"MCP2P_WEBVIEW_HARD_LIMIT_MB": "10"}) == DEFAULT_HARD_LIMIT_MB
    assert hard_limit_from_env({}) == DEFAULT_HARD_LIMIT_MB


def test_a_fast_climb_raises_a_prealert_without_acting_and_speeds_up_sampling() -> None:
    clock = _Clock()
    alerts: List[Dict[str, Any]] = []
    trips: List[Dict[str, Any]] = []
    g = _guard([200, 210, 330], clock, on_trip=trips.append, on_prealert=alerts.append, watch_slope_mb=100.0)
    assert g.current_interval_s == g.calm_interval_s
    for _ in range(3):
        assert g.sample_once() is None
        clock.advance(1.0)
    assert len(alerts) == 1 and alerts[0]["kind"] == "prealert" and alerts[0]["reason"] == "slope"
    assert trips == []
    assert g.state == "watch" and g.current_interval_s == g.watch_interval_s < g.calm_interval_s


def test_reaching_half_the_limit_also_raises_a_prealert_once() -> None:
    clock = _Clock()
    alerts: List[Dict[str, Any]] = []
    g = _guard([300, 520, 560, 600], clock, on_prealert=alerts.append)
    for _ in range(4):
        g.sample_once()
        clock.advance(1.0)
    assert len(alerts) == 1 and alerts[0]["reason"] == "level"


def test_arm_enters_watch_without_a_report_and_returns_to_calm_after_the_hold() -> None:
    clock = _Clock()
    alerts: List[Dict[str, Any]] = []
    g = _guard([200] * 10, clock, on_prealert=alerts.append, watch_hold_s=10.0)
    g.arm("restore")
    g.sample_once()
    assert g.state == "watch" and alerts == []
    clock.advance(11.0)
    g.sample_once()
    assert g.state == "calm"


def test_trip_report_has_kind_snapshot_and_the_last_prealert() -> None:
    clock = _Clock()
    trips: List[Dict[str, Any]] = []
    g = _guard(
        [200, 330, 1500],
        clock,
        on_trip=trips.append,
        on_prealert=lambda r: None,
        snapshot=lambda baseline: {"panes": [{"pane_id": "pane_1", "tree_rss_mb": 900}], "baseline_seen": baseline is not None},
        watch_slope_mb=100.0,
    )
    for _ in range(3):
        report = g.sample_once()
        clock.advance(1.0)
    assert report is not None and report["kind"] == "trip" and report["reason"] == "limit"
    assert report["snapshot"]["panes"][0]["pane_id"] == "pane_1"
    assert report["snapshot"]["baseline_seen"] is True  # la línea base se tomó al entrar en vigilancia
    assert report["prealert"]["kind"] == "prealert"


def test_a_failing_snapshot_provider_does_not_break_the_trip() -> None:
    clock = _Clock()

    def boom(baseline: Any) -> Dict[str, Any]:
        raise RuntimeError("sin psutil")

    g = _guard([200, 2000], clock, snapshot=boom)
    g.sample_once()
    clock.advance(1.0)
    report = g.sample_once()
    assert report is not None and "sin psutil" in report["snapshot"]["error"]


def test_hard_limit_runs_the_hard_action_even_during_the_trip_cooldown() -> None:
    clock = _Clock()
    trips: List[Dict[str, Any]] = []
    hard: List[Dict[str, Any]] = []
    g = _guard(
        [200, 1500, 4500],
        clock,
        on_trip=trips.append,
        hard_action=hard.append,
        hard_limit_mb=4096.0,
        cooldown_s=120.0,
    )
    g.sample_once()
    clock.advance(1.0)
    assert g.sample_once()["kind"] == "trip"
    clock.advance(1.0)
    report = g.sample_once()  # sigue creciendo pese al corte: el enfriamiento del corte no frena la parada dura
    assert report is not None and report["kind"] == "hard" and report["reason"] == "hard"
    assert len(hard) == 1 and len(trips) == 1


def test_hard_action_has_its_own_cooldown() -> None:
    clock = _Clock()
    hard: List[Dict[str, Any]] = []
    g = _guard([5000, 5000, 5000], clock, hard_action=hard.append, hard_limit_mb=4096.0)
    g.sample_once()
    clock.advance(1.0)
    g.sample_once()
    assert len(hard) == 1


def test_log_mode_never_kills_anything() -> None:
    clock = _Clock()
    hard: List[Dict[str, Any]] = []
    g = _guard([5000], clock, mode="log", hard_action=hard.append, hard_limit_mb=4096.0)
    report = g.sample_once()
    assert report is not None and report["kind"] == "hard" and hard == []


def test_wake_event_makes_the_loop_react_without_waiting_for_the_calm_interval() -> None:
    values = iter([200.0] * 1000)
    seen: List[float] = []

    def probe() -> float:
        seen.append(time.monotonic())
        return next(values)

    g = WebviewResourceGuard(
        probe_mb=probe, on_trip=lambda r: None, stats=RpcStats(), calm_interval_s=30.0, watch_interval_s=0.05
    )
    g.start()
    try:
        time.sleep(0.15)
        before = len(seen)
        g.arm("spawn")  # despierta al hilo aunque la espera tranquila sea de 30 s
        time.sleep(0.4)
        assert len(seen) - before >= 3
    finally:
        g.stop()


# -- informes: prefijo por tipo y poda ----------------------------------------------------------------------------------


def test_write_report_prefix_and_pruning(tmp_path: Path) -> None:
    for i in range(25):
        p = write_report({"i": i}, tmp_path, prefix="webview_prealert", keep=20)
        assert p is not None
        os.utime(p, (1000 + i, 1000 + i))
    files = sorted(tmp_path.glob("webview_prealert_*.json"))
    assert len(files) == 20 and all(f.name.startswith("webview_prealert_") for f in files)


# -- guardián de ventana completo ---------------------------------------------------------------------------------------


class _Win:
    def __init__(self) -> None:
        self.loaded: List[str] = []

    def evaluate_js(self, script: str) -> Optional[str]:
        return json.dumps({"jsHeapMB": 10, "terminals": []})

    def get_current_url(self) -> str:
        return "file:///app/index.html"

    def load_url(self, url: str) -> None:
        self.loaded.append(url)


def test_window_guard_prealert_writes_a_report_and_does_not_reload(tmp_path: Path) -> None:
    window = _Win()
    g = build_window_guard(window, "file:///fb.html", tmp_path, mode="reload", limit_mb=1000.0, snapshot_provider=lambda b: {"ok": 1})
    values = iter([200.0, 210.0, 400.0])
    g._probe_mb = lambda: next(values)
    for _ in range(3):
        g.sample_once()  # reloj real: las tres muestras caen dentro de la ventana de pendiente
    assert list(tmp_path.glob("webview_prealert_*.json"))
    assert window.loaded == []


def test_window_guard_hard_action_kills_the_web_process_then_reloads(tmp_path: Path) -> None:
    window = _Win()
    killed: List[int] = []
    g = build_window_guard(
        window,
        "file:///fb.html",
        tmp_path,
        mode="reload",
        limit_mb=1000.0,
        hard_limit_mb=4096.0,
        reload_delay_s=0.0,
        kill_web_process=lambda: killed.append(1) or 1234,
        snapshot_provider=lambda b: {"ok": 1},
    )
    g._probe_mb = lambda: 5000.0
    report = g.sample_once()
    assert report is not None and report["kind"] == "hard" and killed == [1]
    assert report["killed_pid"] == 1234
    assert list(tmp_path.glob("webview_runaway_*.json"))
    for _ in range(50):
        if "file:///app/index.html" in window.loaded:
            break
        time.sleep(0.02)
    assert "file:///app/index.html" in window.loaded


# -- terminales: instantánea por panel y marcas -------------------------------------------------------------------------


@pytest.mark.skipif(sys.platform == "win32", reason="usa el conector POSIX")
def test_resource_snapshot_describes_each_live_pane_and_leaves_crumbs(tmp_path: Path) -> None:
    from src.adapters.terminal.pty_host import PosixPtyHostConnector

    bc.BREADCRUMBS.clear()
    host = PosixPtyHostConnector(max_panes=2)
    try:
        spawned = host.spawn_session(
            pane_id=1, command=[sys.executable, "-c", "import time; time.sleep(30)"], cwd=str(tmp_path), cols=80, rows=24
        )
        assert spawned["success"] is True
        rows = host.resource_snapshot()
        assert len(rows) == 1
        row = rows[0]
        assert row["pane_id"] == "pane_1" and row["alive"] is True and row["tree_processes"] >= 1 and row["tree_rss_mb"] > 0
        assert {"session_id", "cli_profile", "pid", "ring_bytes", "ring_max_bytes", "output_chunks", "paused", "reader_alive"} <= set(row)
        host.close_session(1)
        kinds = [c["kind"] for c in bc.BREADCRUMBS.recent()]
        assert kinds.index("pty.spawn.begin") < kinds.index("pty.spawn.ok") < kinds.index("pty.close")
        assert host.resource_snapshot() == []
    finally:
        host.close()


def test_a_big_poll_leaves_a_crumb_but_a_small_one_does_not(tmp_path: Path) -> None:
    from src.adapters.terminal import pty_common

    class _Session:
        pane_id, session_id, pid, paused = "pane_1", "sess_1", 0, False

        def __init__(self) -> None:
            self.buffer = pty_common.PtyOutputRingBuffer(max_bytes=400_000)

        def is_alive(self) -> bool:
            return False

        def exit_code(self) -> int:
            return 0

    host = pty_common.PtyHostBase.__new__(pty_common.PtyHostBase)
    session = _Session()
    host._lock = threading.RLock()
    host._sessions = {"pane_1": session}
    host.max_panes_value = 4
    host._normalize_pane = lambda pane: ("pane_1", 1)  # type: ignore[method-assign]
    host._compute_session_activity = lambda s: {"state": "exited", "source": "process_state", "idle": False}  # type: ignore[method-assign]
    bc.BREADCRUMBS.clear()
    session.buffer.append("x" * 100)
    host.poll_output("pane_1", 0)
    assert not [c for c in bc.BREADCRUMBS.recent() if c["kind"] == "pty.poll.big"]
    session.buffer.append("y" * 70_000)
    host.poll_output("pane_1", 0)
    assert [c for c in bc.BREADCRUMBS.recent() if c["kind"] == "pty.poll.big"]


# -- puente: desglose por terminal y adaptador del guardián -------------------------------------------------------------


def test_rpc_wrapper_records_the_pane_and_input_size_for_terminal_calls() -> None:
    from src.app.api_bridge import _make_public_rpc
    from src.app.webview_guard import RPC_STATS

    def pty_write_input(pane_id: Any, data: str, is_human: bool = True) -> Dict[str, Any]:
        return {"success": True}

    def pty_set_cli_path(cli_id: Any, path: Any) -> Dict[str, Any]:
        return {"success": True}

    before = {r["key"]: r for r in RPC_STATS.by_key(30.0, limit=50)}
    _make_public_rpc("pty_write_input", pty_write_input)("pane_77", "hola")
    _make_public_rpc("pty_set_cli_path", pty_set_cli_path)("claude", "/bin/claude")
    rows = {r["key"]: r for r in RPC_STATS.by_key(30.0, limit=50)}
    assert rows["pane_77"]["in_bytes"] - (before.get("pane_77", {}).get("in_bytes", 0)) == 4
    assert "claude" not in rows  # el primer argumento de esta llamada es un CLI, no un panel


def test_guardian_adapter_snapshot_and_page_trail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from conftest import make_test_db
    from src.app.api_bridge import ApiBridge
    from src.app.ui_adapters.guardian_ui import GuardianUIAdapter

    monkeypatch.setattr(GuardianUIAdapter, "diagnostics_dir", staticmethod(lambda: tmp_path))
    bridge = ApiBridge(db_manager=make_test_db())
    try:
        snap_res = bridge.guardian_capture_snapshot({"jsHeapMB": 5})
        assert snap_res["success"] is True and Path(snap_res["path"]).name.startswith("webview_snapshot_")
        saved = json.loads(Path(snap_res["path"]).read_text(encoding="utf-8"))
        assert saved["kind"] == "snapshot" and saved["page"] == {"jsHeapMB": 5} and "python_threads" in saved["snapshot"]

        # Sin informe reciente no se guarda nada; con uno, el rastro queda al lado y solo una vez.
        trail = [{"kind": "term.write", "bytes": 10, "x": "a" * 5000}] * 3
        assert bridge.guardian_attach_page_trail(trail)["attached"] is False
        (tmp_path / "webview_prealert_20261201T000000000000Z.json").write_text("{}", encoding="utf-8")
        first = bridge.guardian_attach_page_trail(trail)
        assert first["attached"] is True
        content = json.loads(Path(first["path"]).read_text(encoding="utf-8"))
        assert len(content["trail"]) == 3 and len(content["trail"][0]["x"]) <= 300
        assert bridge.guardian_attach_page_trail(trail)["attached"] is False
        assert bridge.guardian_attach_page_trail("no es una lista")["attached"] is False
    finally:
        bridge._close_terminal_matrix()
        bridge.core_kernel.close()


def test_guardian_methods_are_exposed_to_the_window() -> None:
    from conftest import make_test_db
    from src.app.api_bridge import ApiBridge

    bridge = ApiBridge(db_manager=make_test_db())
    try:
        names = {f.__name__ for f in bridge.public_js_functions()}
    finally:
        bridge._close_terminal_matrix()
        bridge.core_kernel.close()
    assert {"guardian_capture_snapshot", "guardian_attach_page_trail"} <= names
    assert "panes_snapshot" not in names and "guardian_ui" not in names


# -- el guardián no depende de la ventana para actuar (cuelgue real 2026-12-01) ---------------------------------------


class _DeafWin(_Win):
    """Ventana cuyo hilo gráfico no atiende: `get_current_url` espera a que se mate el proceso web."""

    def __init__(self) -> None:
        super().__init__()
        self.release = threading.Event()

    def get_current_url(self) -> str:
        self.release.wait(30.0)
        return "file:///app/index.html"


def test_hard_action_kills_first_and_never_waits_for_a_window_that_does_not_answer(tmp_path: Path) -> None:
    window = _DeafWin()
    killed: List[float] = []
    g = build_window_guard(
        window, "file:///fb.html", tmp_path, mode="reload", limit_mb=1000.0, hard_limit_mb=4096.0,
        reload_delay_s=0.0, url_timeout_s=0.2,
        kill_web_process=lambda: killed.append(time.monotonic()) or 1234,
        snapshot_provider=lambda b: {"ok": 1},
    )
    g._probe_mb = lambda: 5000.0
    started = time.monotonic()
    try:
        report = g.sample_once()
        elapsed = time.monotonic() - started
        assert report is not None and report["kind"] == "hard" and report["killed_pid"] == 1234
        assert killed and killed[0] - started < 0.15  # mata antes de preguntar nada a la ventana
        assert elapsed < 1.0 and list(tmp_path.glob("webview_runaway_*.json"))
        for _ in range(100):  # sin respuesta de la ventana recarga con la dirección de respaldo
            if "file:///fb.html" in window.loaded:
                break
            time.sleep(0.02)
        assert "file:///fb.html" in window.loaded
    finally:
        window.release.set()


def test_trip_action_does_not_block_the_guard_on_a_window_that_does_not_answer(tmp_path: Path) -> None:
    window = _DeafWin()
    g = build_window_guard(
        window, "file:///fb.html", tmp_path, mode="reload", limit_mb=1000.0, reload_delay_s=0.0,
        url_timeout_s=0.2, snapshot_provider=lambda b: {"ok": 1},
    )
    g._probe_mb = lambda: 1500.0
    started = time.monotonic()
    try:
        report = g.sample_once()
        assert report is not None and report["kind"] == "trip"
        assert time.monotonic() - started < 2.0 + 0.5  # diagnóstico de página (1,5 s) + dirección (0,2 s) como mucho
    finally:
        window.release.set()


# -- las líneas de comando de los informes no llevan secretos ------------------------------------------------------------


@pytest.mark.parametrize(
    "parts, secret",
    [
        (["npm", "exec", "mcp-remote", "https://x.example/mcp", "--header", "X-Goog-Api-Key: AIzaSyDUMMYDUMMYDUMMYDUMMYDUMMY12345"], "AIzaSyDUMMY"),
        (["node", "srv.mjs", "--token", "supersecretvalue"], "supersecretvalue"),
        (["node", "srv.mjs", "--api-key=abc123xyz"], "abc123xyz"),
        (["curl", "-H", "Authorization: Bearer ghp_abcdefghijklmnopqrstuvwxyz0123456789"], "ghp_abcdefghij"),
        (["python", "x.py", "PASSWORD=hunter2"], "hunter2"),
    ],
)
def test_process_command_lines_are_redacted(parts: List[str], secret: str) -> None:
    class _P:
        def cmdline(self) -> List[str]:
            return parts

    out = snap._short_cmd(_P())
    assert secret not in out and out  # queda el programa, sin el valor secreto
    assert snap.redact_text(" ".join(parts)).count(secret) == 0


# -- secuencias de control con cuenta enorme (hipótesis del bloqueo de xterm: `CSI n b` reserva n celdas) ---------------


def test_scan_big_csi_finds_huge_counts_and_ignores_normal_sequences() -> None:
    from src.adapters.terminal.csi_watch import scan_big_csi

    normal = "\x1b[38;2;255;100;0m\x1b[10;20H\x1b[2J\x1b[?1049h\x1b[5000C hola"
    assert scan_big_csi(normal) == []
    hits = scan_big_csi("antes\x1b[1m x\x1b[2147483647b despues\x1b[99999C")
    assert [(h["n"], h["final"]) for h in hits] == [(2147483647, "b"), (99999, "C")]
    assert "\\x1b[2147483647b" in hits[0]["ctx"] and len(hits[0]["ctx"]) <= 120  # contexto escapado y acotado
    many = "\x1b[100000b" * 50
    assert len(scan_big_csi(many)) <= 5  # nunca inunda el informe


def test_a_poll_with_a_huge_csi_count_leaves_a_crumb(tmp_path: Path) -> None:
    from src.adapters.terminal import pty_common

    class _Session:
        pane_id, session_id, pid, paused, cli_profile = "pane_1", "sess_1", 0, False, "opencode"

        def __init__(self) -> None:
            self.buffer = pty_common.PtyOutputRingBuffer(max_bytes=400_000)

        def is_alive(self) -> bool:
            return False

        def exit_code(self) -> int:
            return 0

    host = pty_common.PtyHostBase.__new__(pty_common.PtyHostBase)
    session = _Session()
    host._lock = threading.RLock()
    host._sessions = {"pane_1": session}
    host.max_panes_value = 4
    host._normalize_pane = lambda pane: ("pane_1", 1)  # type: ignore[method-assign]
    host._compute_session_activity = lambda s: {"state": "exited", "source": "process_state", "idle": False}  # type: ignore[method-assign]
    bc.BREADCRUMBS.clear()
    session.buffer.append("\x1b[31mnormal\x1b[0m\x1b[10;5H")
    host.poll_output("pane_1", 0)
    assert not [c for c in bc.BREADCRUMBS.recent() if c["kind"] == "pty.csi.big"]
    session.buffer.append("x\x1b[1500000000b")
    host.poll_output("pane_1", 0)
    marks = [c for c in bc.BREADCRUMBS.recent() if c["kind"] == "pty.csi.big"]
    assert marks and marks[0]["pane"] == "pane_1" and marks[0]["n"] == 1500000000 and marks[0]["final"] == "b"
    assert marks[0]["cli"] == "opencode"


# -- baliza de la página: lo que hacía la ventana justo antes de colgarse llega al backend en el momento ------------------


def test_page_beacon_ring_keeps_the_latest_events_and_cleans_untrusted_fields() -> None:
    from src.runtime.page_beacons import MAX_EVENTS, PageBeaconRing

    ring = PageBeaconRing(clock=lambda: 1000.0)
    ring.add([{"t": 5, "kind": "pane.pointerdown", "pane": "pane_3", "mouse": "any", "x": "a" * 900}], heap_mb=212.4)
    ring.add("no es una lista")
    ring.add([None, 7, {"kind": ""}])  # basura: se ignora sin lanzar
    (event,) = ring.recent()
    assert event["kind"] == "pane.pointerdown" and event["pane"] == "pane_3" and event["mouse"] == "any"
    assert event["t"] == 1000.0 and event["page_t"] == 5 and event["heap_mb"] == 212.4
    assert len(event["x"]) <= 160
    total = MAX_EVENTS + 50
    for start in range(0, total, 50):  # cada lote se limita; el anillo se limita aparte
        ring.add([{"kind": f"k{i}"} for i in range(start, start + 50)])
    assert len(ring.recent()) == MAX_EVENTS and ring.recent()[-1]["kind"] == f"k{total - 1}"
    assert ring.add([{"kind": f"b{i}"} for i in range(500)]) == 100


def test_snapshot_includes_the_page_beacons() -> None:
    from src.app.guard_snapshot import build_snapshot
    from src.runtime.page_beacons import PAGE_BEACONS

    PAGE_BEACONS.clear()
    PAGE_BEACONS.add([{"kind": "pane.wheel", "pane": "pane_3"}])
    snap = build_snapshot(web_pid=None, panes_provider=None, rpc_by_key=None, baseline=None)
    assert [b["kind"] for b in snap["page_beacons"]] == ["pane.wheel"]


def test_guardian_beacon_is_exposed_and_stores_what_the_page_sends() -> None:
    from conftest import make_test_db
    from src.app.api_bridge import ApiBridge
    from src.runtime.page_beacons import PAGE_BEACONS

    PAGE_BEACONS.clear()
    bridge = ApiBridge(db_manager=make_test_db())
    try:
        names = {f.__name__ for f in bridge.public_js_functions()}
        assert "guardian_beacon" in names
        res = bridge.guardian_beacon([{"t": 1, "kind": "term.resize", "pane": "pane_3"}], 150.5)
        assert res["success"] is True and res["stored"] == 1
        assert bridge.guardian_beacon("nada", None)["stored"] == 0
    finally:
        bridge._close_terminal_matrix()
        bridge.core_kernel.close()
    assert PAGE_BEACONS.recent()[-1]["kind"] == "term.resize"


def test_ui_target_adds_the_mouse_off_flag_only_when_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    from src.app import main as app_main

    monkeypatch.delenv("MCP2P_TERM_MOUSE", raising=False)
    base = app_main.get_ui_target()
    assert "?" not in base
    monkeypatch.setenv("MCP2P_TERM_MOUSE", "off")
    assert app_main.get_ui_target() == base + "?term_mouse=off"
    monkeypatch.setenv("MCP2P_TERM_MOUSE", "on")
    assert app_main.get_ui_target() == base
    # Segundo interruptor A/B: sin proveedor de enlaces; los dos se pueden combinar.
    monkeypatch.delenv("MCP2P_TERM_MOUSE", raising=False)
    monkeypatch.setenv("MCP2P_TERM_LINKS", "off")
    assert app_main.get_ui_target() == base + "?term_links=off"
    monkeypatch.setenv("MCP2P_TERM_MOUSE", "off")
    assert app_main.get_ui_target() == base + "?term_mouse=off&term_links=off"
