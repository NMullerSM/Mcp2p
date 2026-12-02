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
from tools.devkit.ui_client import BridgeUiClient
from tools.devkit.panes import PaneDriver

inst = start_instance()                       # crea el sandbox y lanza la app aislada
bridge = BridgeClient(inst.manifest)
ui = BridgeUiClient(bridge)                   # la pagina se maneja por el puente autenticado
driver = PaneDriver(bridge, ui)
pane = driver.open_fixture("tui_spinner")     # abre un terminal de prueba en la ventana
print(driver.read(pane))
inst.stop(cleanup=True)
```

## Qué aísla el sandbox (`/tmp/mcp2p-dev-<8 hex>`)

Base de datos, identidad (`MCP2P_HOME`, sin llavero del sistema), datos y `workspace/` (`MCP2P_DATA_DIR`), canal del operador, puertos
(MCP y LAN), `HOME` y `XDG_*`. El directorio lleva un archivo marcador, es del usuario y es `0700`: la app **no acepta** como sandbox una
carpeta cualquiera que alguien exporte en `MCP2P_SANDBOX_DIR` (p. ej. `$HOME`), y el puente solo arranca si la base de datos, `MCP2P_HOME` y
la carpeta de datos estan dentro. La red LAN/P2P y la señalización quedan apagadas. El entorno **no hereda** variables con
`TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`, `GH_*`/`GITHUB_*` ni ninguna `MCP2P_*` del padre; tampoco `SSH_*`, `GPG_*`, `GNUPG*`, `KRB5*`, `GIT_ASKPASS`, `GIT_SSH*`, `AWS_*`, `AZURE_*` ni `GOOGLE_APPLICATION*`. El guardián mata la ventana a 1,5 GB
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

## Seguridad: por qué no hay inspector de WebKit

El inspector remoto de WebKit (`WEBKIT_INSPECTOR_HTTP_SERVER`) **acepta WebSockets de cualquier `Origin`** (verificado el 2026-12-02): una
web abierta en el navegador podría ejecutar JavaScript en la ventana y llamar a toda la API de la app, saltándose el token, la lista
blanca y la auditoría. Por eso la página se maneja con `ui.eval`, `ui.dom` y `ui.console_errors` del puente autenticado
(`window.evaluate_js` de pywebview), y un gancho de errores de la página solo existe con `?dev_mode=1`.

Aun así, `ui_eval` equivale a la API completa de la ventana: úsalo solo con instancias de pruebas y no expongas el token. La respuesta
automática a diálogos nativos (decisión B) solo vale **dentro de una llamada del puente** (`pty_spawn_pane` con comando propio, etc.);
lo que dispare la propia página conserva el diálogo real.

## Limitación conocida

Si la página está colgada, `ui.eval` devuelve `TIMEOUT` (la llamada va en un hilo con tiempo máximo) en vez de colgar al cliente; para
un cuelgue real, mirar `report` y `guardian.reports`.
