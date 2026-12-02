"""Cliente del puente de desarrollo (HTTP JSON-RPC en loopback con token)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Mapping


class BridgeError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class BridgeClient:
    def __init__(self, manifest: Mapping[str, Any], timeout: float = 30.0) -> None:
        self._url = f"http://127.0.0.1:{int(manifest['bridge_port'])}/rpc"
        self._token = Path(manifest["token_file"]).read_text(encoding="utf-8").strip()
        self._timeout = timeout
        self._next_id = 0

    def rpc(self, method: str, **params: Any) -> Any:
        self._next_id += 1
        body = json.dumps({"id": self._next_id, "method": method, "params": params}).encode("utf-8")
        request = urllib.request.Request(
            self._url, data=body, headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                payload: Dict[str, Any] = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                error = json.loads(exc.read().decode("utf-8")).get("error", {})
            except (ValueError, OSError):
                error = {}
            raise BridgeError(str(error.get("code") or f"HTTP_{exc.code}"), str(error.get("message") or exc.reason)) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise BridgeError("UNREACHABLE", f"El puente de desarrollo no responde: {exc}") from exc
        if "error" in payload:
            raise BridgeError(str(payload["error"].get("code", "ERROR")), str(payload["error"].get("message", "")))
        return payload.get("result")

    def call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        return self.rpc("bridge.call", name=name, args=list(args), kwargs=kwargs)
