"""Informe del devkit: clasifica los fallos en frontend, backend o guardian."""

from __future__ import annotations

from tools.devkit.report import build_report

TRACEBACK = [
    "Traceback (most recent call last):",
    '  File "/app/x.py", line 3, in f',
    "ValueError: roto",
]


def test_a_clean_run_has_the_clean_verdict() -> None:
    report = build_report([], ["INFO     todo bien", "WARNING  aviso sin importancia"], [])
    assert report["verdict"] == "limpio"
    assert report["frontend"] == [] and report["backend"] == [] and report["guardian"] == []
    assert "sin fallos" in report["summary"].lower()


def test_a_console_error_is_a_frontend_failure() -> None:
    report = build_report([{"text": "ReferenceError: x is not defined", "source": "javascript"}], [], [])
    assert report["verdict"] == "frontend"
    assert report["frontend"][0]["text"] == "ReferenceError: x is not defined"


def test_a_traceback_or_an_error_level_line_is_a_backend_failure() -> None:
    assert build_report([], TRACEBACK, [])["verdict"] == "backend"
    assert build_report([], ["[02/12/26 18:22:34] ERROR    WebKitJavascriptError: Unsupported result type (601)"], [])["verdict"] == "backend"
    assert build_report([], ["CRITICAL: sin disco"], [])["verdict"] == "backend"
    assert build_report([], ["ERROR:mcp2p.app:fallo"], [])["verdict"] == "backend"


def test_the_word_error_inside_a_normal_line_is_not_a_failure() -> None:
    lines = [
        "INFO     Se corrigio el error de la tarea 12",
        "WARNING  posible error futuro, ignorado",
        "INFO     127.0.0.1:4242 - \"POST /mcp HTTP/1.1\" 200",
        "INFO     linea con terror y mirror en medio",
    ]
    assert build_report([], lines, [])["verdict"] == "limpio"


def test_a_guardian_report_is_a_guardian_failure() -> None:
    reports = [{"file": "webview_runaway_X.json", "kind": "runaway", "rss_mb": 4100}]
    report = build_report([], [], reports)
    assert report["verdict"] == "guardian"
    assert report["guardian"] == reports
    assert "4100" in report["summary"] or "runaway" in report["summary"]


def test_failures_on_several_sides_are_mixed() -> None:
    report = build_report([{"text": "boom"}], TRACEBACK, [{"file": "a.json", "kind": "prealert"}])
    assert report["verdict"] == "mixto"
    assert report["frontend"] and report["backend"] and report["guardian"]


def test_repeated_identical_errors_are_grouped_with_a_count() -> None:
    errors = [{"text": "mismo"}] * 3 + [{"text": "otro"}]
    report = build_report(errors, ["ERROR  repetido"] * 4, [])
    assert {e["text"]: e["count"] for e in report["frontend"]} == {"mismo": 3, "otro": 1}
    assert report["backend"][0]["count"] == 4


def test_malformed_inputs_never_raise_and_long_texts_are_truncated() -> None:
    report = build_report([None, 5, {"sin_texto": 1}, {"text": "x" * 5000}], [None, 7, "ERROR " + "y" * 5000], None)  # type: ignore[list-item,arg-type]
    assert report["verdict"] == "mixto"
    assert all(len(e["text"]) <= 501 for e in report["frontend"])
    assert all(len(e["text"]) <= 501 for e in report["backend"])


def test_the_number_of_listed_failures_is_capped() -> None:
    errors = [{"text": f"e{i}"} for i in range(500)]
    report = build_report(errors, [], [])
    assert len(report["frontend"]) <= 50
    assert report["frontend_total"] == 500


def test_the_devkit_bridge_failure_line_counts_even_without_a_level_name() -> None:
    line = "devkit: pty_poll_output fallo: TypeError: falta pane_id"
    report = build_report([], [line], [])
    assert report["verdict"] == "backend"
    assert report["backend"][0]["text"] == line


def test_system_noise_from_gstreamer_and_gtk_is_not_a_backend_failure() -> None:
    noise = [
        "** (gst-plugin-scanner:889980): CRITICAL **: 20:17:40.073: _dma_fmt_to_dma_drm_fmts: assertion failed",
        "(MainThread:1): Gtk-WARNING **: no se pudo cargar el modulo",
        "Gdk-CRITICAL **: gdk_window_get_state: assertion 'GDK_IS_WINDOW' failed",
    ]
    assert build_report([], noise, [])["verdict"] == "limpio"


def test_a_real_error_next_to_system_noise_still_counts() -> None:
    lines = ["** (gst-plugin-scanner:1): CRITICAL **: ruido", "[02/12/26 18:22:34] ERROR    algo real fallo"]
    report = build_report([], lines, [])
    assert [e["text"] for e in report["backend"]] == ["[02/12/26 18:22:34] ERROR    algo real fallo"]
