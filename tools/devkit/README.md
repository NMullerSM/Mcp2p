# devkit — modo de pruebas de MCP2P

Permite que un agente (o una persona) arranque una **instancia aislada** de MCP2P, abra terminales de prueba, lea la página y el
backend, y obtenga un informe de qué falla y de qué lado. Solo Linux/WebKitGTK. No se incluye en los instaladores.

## Cómo se activa (y cómo no)

- Solo con `MCP2P_DEV_MODE=1`. Un binario empaquetado (`sys.frozen`) lo ignora **todo**, incluidas `MCP2P_HOME` y `MCP2P_DATA_DIR`.
- Sin la variable no se abre ningún puerto ni cambia ninguna ruta; la app arranca como siempre.
- Con ella, la ventana muestra la banda **«MODO DE PRUEBAS — instancia aislada»**.
- Todo escucha solo en `127.0.0.1`, con un token aleatorio por instancia (`<sandbox>/dev_token`, modo `0600`).

## Uso desde un agente (servidor MCP)

```bash
claude mcp add mcp2p-devkit -- /ruta/al/repo/.venv/bin/python -m tools.devkit
```

Herramientas: `start`, `stop`, `status`, `call`, `ui_eval`, `ui_dom`, `panes_open`, `panes_send`, `panes_read`, `logs`, `report`.
Cada respuesta es JSON; un fallo trae `{"error": {"code", "message"}}` (`FORBIDDEN`, `TIMEOUT`, `NO_INSTANCE`, `BAD_REQUEST`…).
Ninguna herramienta devuelve el token.

## Uso desde Python

```python
from tools.devkit.instance import start_instance
from tools.devkit.bridge_client import BridgeClient
from tools.devkit.inspector import InspectorClient
from tools.devkit.panes import PaneDriver

inst = start_instance()                       # crea el sandbox y lanza la app aislada
ui = InspectorClient("127.0.0.1", inst.sandbox.ports["inspector"]); ui.connect()
driver = PaneDriver(BridgeClient(inst.manifest), ui)
pane = driver.open_fixture("tui_spinner")     # abre un terminal de prueba en la ventana
print(driver.read(pane))
inst.stop(cleanup=True)
```

## Qué aísla el sandbox (`/tmp/mcp2p-dev-<8 hex>`)

Base de datos, identidad (`MCP2P_HOME`, sin llavero del sistema), datos y `workspace/` (`MCP2P_DATA_DIR`), canal del operador, puertos
(MCP, LAN, inspector), `HOME` y `XDG_*`. La red LAN/P2P y la señalización quedan apagadas. El entorno **no hereda** variables con
`TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`, `GH_*`/`GITHUB_*` ni ninguna `MCP2P_*` del padre. El guardián mata la ventana a 1,5 GB
(en vez de 4 GB) si algo vuelve a desbordarla.

## Qué expone el puente

**Lista blanca** (`src/app/devkit/whitelist.py`): lecturas (`get_*`, `list_*`, `is_*`) y un conjunto fijo de `pty_*`; todo nombre con
una palabra sensible (`pat`, `token`, `secret`, `key`, `signing`, `signaling`, `invite`, `push`, `delete`, `remove`, `reset`…) se
bloquea siempre. Cada llamada queda en `<sandbox>/devkit_audit.jsonl` (los campos `token|secret|password` se ocultan).

## Terminales de fixture (`tools/devkit/fixtures/`)

| Fixture | Qué emula |
|---|---|
| `tui_wrapped_altscreen` | Pantalla alterna con **todas** las filas encadenadas: el caso que colgó la ventana (2026-12-02) |
| `tui_mouse_modes` | Modos de ratón 1000/1002/1003/1006, foco 1004, pegado 2004 y salida sincronizada 2026 |
| `tui_spinner` | Una fila que se repinta cada ~60 ms con el cursor parpadeando |

## Pruebas

```bash
.venv/bin/python -m pytest tests/ -q                 # unitarias (no abren ventanas)
.venv/bin/python -m pytest tests/devkit -m devkit -q # integración: abre una ventana real aislada (~25 s)
```

La prueba `test_regression_hover_wrapped_altscreen.py` **falla si se revierte la cota** `row < total && rows < MAX_ROWS` de
`frontend/src/components/terminals/terminalLinks.js` (comprobado el 2026-12-02) y pasa con ella.

## Qué no hace (v1)

CLIs reales (claude, opencode, agy) — usarían el `HOME` real o no tendrían credenciales —, capturas de pantalla, Windows/macOS y la
conexión de solo lectura a la app abierta (fase 2).

## Limitación conocida

El inspector de WebKit atiende sus mensajes en el hilo principal de la página: si la página está colgada **no responde**. Por eso toda
espera tiene tiempo máximo (`InspectorTimeout`); para un cuelgue real, mirar `report`/`guardian.reports`.
