"""Ciclo de vida del devkit: sin instancias, procesos ni archivos huerfanos al fallar o al salir."""

from __future__ import annotations

import gc
import os
import stat
import warnings
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List

import psutil
import pytest

from tools.devkit import instance as instance_mod
from tools.devkit.instance import start_instance
from tools.devkit.mcp_server import DevkitSession, create_devkit_server, serve
from tools.devkit.sandbox import Sandbox, create_sandbox


@pytest.fixture(autouse=True)
def _no_frontend_build(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(instance_mod, "ensure_frontend_built", lambda: None)


def _fake_python(tmp_path: Path, body: str) -> str:
    script = tmp_path / "fake_python.sh"
    script.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


def _tracked_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> List[Sandbox]:
    made: List[Sandbox] = []

    def make() -> Sandbox:
        box = create_sandbox(tmp_path)
        made.append(box)
        return box

    monkeypatch.setattr(instance_mod, "create_sandbox", make)
    return made


# -- start_instance ---------------------------------------------------------------------------------------------------

def test_a_failed_launch_closes_the_log_and_removes_the_sandbox_it_created(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    made = _tracked_sandbox(monkeypatch, tmp_path)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with pytest.raises(FileNotFoundError):
            start_instance(python=str(tmp_path / "no_existe"), timeout=2.0)
        gc.collect()
    assert not [w for w in caught if issubclass(w.category, ResourceWarning) and "app.log" in str(w.message)]
    assert len(made) == 1 and not made[0].root.exists()


def test_a_process_that_dies_at_startup_reports_its_log_and_leaves_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    made = _tracked_sandbox(monkeypatch, tmp_path)
    python = _fake_python(tmp_path, "echo 'fallo de arranque inventado' ; exit 3")
    with pytest.raises(RuntimeError, match="fallo de arranque inventado"):
        start_instance(python=python, timeout=5.0)
    assert not made[0].root.exists()


def test_a_timeout_kills_the_process_and_removes_the_sandbox(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    made = _tracked_sandbox(monkeypatch, tmp_path)
    python = _fake_python(tmp_path, "sleep 60")
    with pytest.raises(TimeoutError):
        start_instance(python=python, timeout=1.0)
    root = str(made[0].root)
    leftovers = [p.pid for p in psutil.process_iter() if _in_sandbox(p, root)]
    assert leftovers == [] and not made[0].root.exists()


def test_an_interrupt_while_waiting_also_stops_the_instance(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    made = _tracked_sandbox(monkeypatch, tmp_path)
    python = _fake_python(
        tmp_path, 'echo \'{"bridge_port": 1, "token_file": "x"}\' > "$MCP2P_SANDBOX_DIR/dev_manifest.json"; sleep 60'
    )

    def interrupted(*_a: Any, **_k: Any) -> bool:
        raise KeyboardInterrupt

    monkeypatch.setattr(instance_mod, "_bridge_answers", interrupted)
    with pytest.raises(KeyboardInterrupt):
        start_instance(python=python, timeout=10.0)
    root = str(made[0].root)
    assert [p.pid for p in psutil.process_iter() if _in_sandbox(p, root)] == []
    assert not made[0].root.exists()


def _in_sandbox(proc: Any, root: str) -> bool:
    try:
        return proc.environ().get("MCP2P_SANDBOX_DIR") == root
    except (psutil.Error, OSError):
        return False


# -- DevkitSession y serve ---------------------------------------------------------------------------------------------

class _Instance:
    def __init__(self) -> None:
        self.manifest = {"pid": 1, "bridge_port": 1, "token_file": "/x", "sandbox": "/tmp/x"}
        self.sandbox = SimpleNamespace(ports={"mcp": 1, "lan": 2})
        self.stopped = False

    def alive(self) -> bool:
        return not self.stopped

    def stop(self, timeout: float = 10.0, *, cleanup: bool = False) -> None:
        self.stopped = True


class _Ui:
    def __init__(self, bridge: Any, timeout: float = 5.0, *, fail: bool = False) -> None:
        self.fail = fail
        self.closed = False

    def connect(self) -> None:
        if self.fail:
            raise RuntimeError("no se pudo conectar con la pagina")

    def wait_for(self, *_a: Any, **_k: Any) -> bool:
        return True

    def close(self) -> None:
        self.closed = True


def test_a_failure_after_the_instance_started_stops_it_and_leaves_the_session_clean() -> None:
    instances: List[_Instance] = []

    def start() -> _Instance:
        instances.append(_Instance())
        return instances[-1]

    uis: List[_Ui] = []

    def ui_factory(bridge: Any) -> _Ui:
        uis.append(_Ui(bridge, fail=len(uis) == 0))  # solo el primer intento falla
        return uis[-1]

    session = DevkitSession(start_fn=start, bridge_factory=lambda m: object(), ui_factory=ui_factory,
                            driver_factory=lambda b, u: object())
    with pytest.raises(RuntimeError, match="pagina"):
        session.start()
    assert instances[0].stopped is True and uis[0].closed is True
    assert session.instance is None and session.running() is False
    # la siguiente llamada arranca una instancia nueva en vez de decir «ya en marcha» o «no hay instancia»
    info = session.start()
    assert info["running"] is True and len(instances) == 2 and info.get("already_running") is None


def test_serve_stops_the_instance_when_the_stdio_server_ends() -> None:
    class Server:
        def run(self, transport: str) -> None:
            return None

    stopped: List[bool] = []
    session = SimpleNamespace(stop=lambda cleanup=False: stopped.append(True))
    serve(session=session, server=Server())
    assert stopped == [True]


def test_serve_stops_the_instance_on_ctrl_c_and_on_errors() -> None:
    class Boom:
        def __init__(self, exc: BaseException) -> None:
            self.exc = exc

        def run(self, transport: str) -> None:
            raise self.exc

    for exc in (KeyboardInterrupt(), RuntimeError("cae el servidor")):
        stopped: List[bool] = []
        session = SimpleNamespace(stop=lambda cleanup=False: stopped.append(True))
        with pytest.raises(type(exc)):
            serve(session=session, server=Boom(exc))
        assert stopped == [True]


def test_serve_stops_the_instance_on_sigterm() -> None:
    import signal

    class Waiting:
        def run(self, transport: str) -> None:
            os.kill(os.getpid(), signal.SIGTERM)  # el agente cierra el proceso

    stopped: List[bool] = []
    session = SimpleNamespace(stop=lambda cleanup=False: stopped.append(True))
    previous = signal.getsignal(signal.SIGTERM)
    try:
        with pytest.raises(SystemExit):
            serve(session=session, server=Waiting())
    finally:
        signal.signal(signal.SIGTERM, previous)
    assert stopped == [True]
