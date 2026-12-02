"""Lanzar, vigilar y parar una instancia aislada de MCP2P en modo pruebas."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from tools.devkit.sandbox import Sandbox, create_sandbox

REPO_ROOT = Path(__file__).resolve().parents[2]


def kill_sandbox_processes(root: Path, *, grace_s: float = 2.0) -> List[int]:
    """Termina todo proceso del usuario cuyo entorno lleve `MCP2P_SANDBOX_DIR=<root>` (incluidos los de WebKit)."""
    import psutil

    target = str(Path(root).resolve())
    found = []
    for proc in psutil.process_iter(["pid"]):
        try:
            if proc.pid != os.getpid() and proc.environ().get("MCP2P_SANDBOX_DIR") == target:
                found.append(proc)
        except (psutil.Error, OSError):
            continue
    for proc in found:
        try:
            proc.terminate()
        except psutil.Error:
            pass
    _, alive = psutil.wait_procs(found, timeout=grace_s)
    for proc in alive:
        try:
            proc.kill()
        except psutil.Error:
            pass
    return [p.pid for p in found]


def frontend_is_stale() -> bool:
    dist = REPO_ROOT / "frontend" / "dist" / "index.html"
    if not dist.exists():
        return True
    newest = max((p.stat().st_mtime for p in (REPO_ROOT / "frontend" / "src").rglob("*") if p.is_file()), default=0.0)
    return newest > dist.stat().st_mtime


def ensure_frontend_built(timeout: float = 300.0) -> None:
    if not frontend_is_stale():
        return
    result = subprocess.run(["npm", "run", "build"], cwd=REPO_ROOT / "frontend", capture_output=True, text=True,
                            timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError("No se pudo compilar el frontend:\n" + (result.stdout + result.stderr)[-1500:])


@dataclass
class DevInstance:
    sandbox: Sandbox
    process: subprocess.Popen
    manifest: Dict[str, Any]

    @property
    def log_path(self) -> Path:
        return self.sandbox.root / "app.log"

    def alive(self) -> bool:
        return self.process.poll() is None

    def stop(self, timeout: float = 10.0, *, cleanup: bool = False) -> None:
        if self.alive():
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                self.process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                self.process.wait(timeout=5)
        kill_sandbox_processes(self.sandbox.root)  # procesos de WebKit u otros que hayan salido del grupo
        if cleanup:
            import shutil

            shutil.rmtree(self.sandbox.root, ignore_errors=True)


def _bridge_answers(manifest: Dict[str, Any]) -> bool:
    try:
        token = Path(manifest["token_file"]).read_text(encoding="utf-8").strip()
        request = urllib.request.Request(
            f"http://127.0.0.1:{manifest['bridge_port']}/rpc",
            data=json.dumps({"id": 1, "method": "bridge.list", "params": {}}).encode("utf-8"),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            return "result" in json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, KeyError):
        return False


_PAGE_READY_JS = "document.readyState === 'complete' && document.title.length > 0"


def wait_for_page(manifest: Dict[str, Any], timeout: float = 30.0, interval: float = 0.3) -> bool:
    """El puente arranca ANTES que la ventana: esperar a que la pagina exista y haya cargado (por `ui.eval`, autenticado)."""
    from tools.devkit.bridge_client import BridgeClient, BridgeError

    deadline = time.time() + timeout
    try:
        client = BridgeClient(manifest, timeout=10.0)
    except (OSError, KeyError, ValueError):
        return False
    while True:
        try:
            if client.rpc("ui.eval", expression=_PAGE_READY_JS, timeout=3.0):
                return True
        except BridgeError:
            pass  # sin ventana todavia, pagina cargando o el puente aun no responde
        if time.time() >= deadline:
            return False
        time.sleep(interval)


def start_instance(*, python: str = sys.executable, timeout: float = 90.0, sandbox: Optional[Sandbox] = None) -> DevInstance:
    """Crea el sandbox, lanza `src/app/main.py` aislado y espera a que el puente y la pagina respondan.

    Si algo falla (el proceso muere, se agota el tiempo, Ctrl-C...) se para todo el arbol de procesos y se borra el sandbox que
    se creo aqui: nunca queda una ventana ni una carpeta huerfanas.
    """
    import shutil

    ensure_frontend_built()
    owns_sandbox = sandbox is None
    sb = sandbox or create_sandbox()
    process: Optional[subprocess.Popen] = None
    instance: Optional[DevInstance] = None
    try:
        with open(sb.root / "app.log", "ab") as log:  # el hijo hereda su propio descriptor; este se cierra siempre
            process = subprocess.Popen(
                [python, str(REPO_ROOT / "src" / "app" / "main.py"), "--db-path", sb.env["MCP2P_DB_PATH"]],
                cwd=REPO_ROOT, env=sb.env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
            )
        instance = DevInstance(sandbox=sb, process=process, manifest={})
        manifest_path = sb.root / "dev_manifest.json"
        deadline = time.time() + timeout
        while time.time() < deadline:
            if not instance.alive():
                tail = instance.log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
                raise RuntimeError(f"La instancia termino al arrancar (codigo {process.returncode}):\n{tail}")
            if manifest_path.exists():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                except ValueError:
                    manifest = {}
                if manifest and _bridge_answers(manifest) and wait_for_page(manifest, timeout=max(1.0, deadline - time.time())):
                    instance.manifest = manifest
                    return instance
            time.sleep(0.3)
        tail = instance.log_path.read_text(encoding="utf-8", errors="replace")[-1500:]
        raise TimeoutError(f"La instancia no estuvo lista en {timeout:.0f} s. Ultimo log:\n{tail}")
    except BaseException:
        if instance is not None:
            instance.stop()
        elif process is not None and process.poll() is None:
            process.kill()
        kill_sandbox_processes(sb.root)
        if owns_sandbox:
            shutil.rmtree(sb.root, ignore_errors=True)
        raise
