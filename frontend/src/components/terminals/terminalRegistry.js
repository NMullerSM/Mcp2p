import { flushTrail, noteTrail } from '../../diagnosticsTrail';

const BIG_REPEAT_COUNT = 10000;
// Modos DEC de seguimiento de raton (X10, normal, boton, cualquier movimiento, UTF-8, SGR, urxvt, pixeles).
const MOUSE_TRACKING_MODES = new Set([9, 1000, 1001, 1002, 1003, 1005, 1006, 1015, 1016]);

/** Prueba A/B del cuelgue: `?term_mouse=off` en la URL (lo pone `MCP2P_TERM_MOUSE=off`) apaga el seguimiento de raton. */
function mouseTrackingDisabled() {
  try {
    return new URLSearchParams(window.location.search).get('term_mouse') === 'off';
  } catch {
    return false;
  }
}

/** Prueba A/B del cuelgue: `?term_links=off` (lo pone `MCP2P_TERM_LINKS=off`) no registra el proveedor de enlaces. */
function linkDetectionDisabled() {
  try {
    return new URLSearchParams(window.location.search).get('term_links') === 'off';
  } catch {
    return false;
  }
}
import { Terminal } from '@xterm/xterm';
import { FitAddon } from '@xterm/addon-fit';
import '@xterm/xterm/css/xterm.css';
import { createUrlLinkProvider } from './terminalLinks';

/**
 * Registro de instancias de xterm, UNA por panel y FUERA de React.
 *
 * Por que fuera: un TUI (claude, codex, opencode...) entra en pantalla alterna (ESC[?1049h) una sola vez
 * al arrancar. Si la instancia se destruyera al cambiar de pestana o de layout, al volver habria
 * que repetir la salida desde el principio y el ring buffer del backend, ya truncado, habria
 * perdido esa entrada: la pantalla quedaria corrupta. Aqui la instancia (y el cursor
 * `nextSeq` de sondeo) sobreviven a cualquier desmontaje de componentes; solo se destruyen al
 * cerrar el panel o al abrir otra sesion en el mismo panel.
 *
 * Solo se usa el renderizador DOM de xterm (el por defecto): run.sh desactiva el compositing
 * de WebKitGTK, asi que nada de WebGL.
 */

const entries = new Map();

const TERMINAL_THEME = {
  background: '#000000',
  foreground: '#d4d4d4',
  cursor: '#d4d4d4',
  cursorAccent: '#000000',
  selectionBackground: 'rgba(106, 169, 255, 0.35)'
};
const FALLBACK_FONT = '"JetBrains Mono", "Fira Code", ui-monospace, SFMono-Regular, Consolas, monospace';

function monoFontFamily() {
  try {
    const value = getComputedStyle(document.documentElement).getPropertyValue('--font-mono').trim();
    return value || FALLBACK_FONT;
  } catch {
    return FALLBACK_FONT;
  }
}

/**
 * Devuelve la instancia del panel o crea una. Si ya hay una para OTRA sesion (el panel se
 * reutiliza), se destruye antes. Un `sessionId` vacio en cualquiera de los lados se considera
 * compatible: el id llega a veces despues de abrir el panel.
 */
export function acquireTerminal(paneId, { sessionId = '', cols = 100, rows = 28 } = {}) {
  const current = entries.get(paneId);
  if (current) {
    const compatible = !current.sessionId || !sessionId || current.sessionId === sessionId;
    if (compatible) {
      if (!current.sessionId && sessionId) current.sessionId = sessionId;
      return current;
    }
    disposeTerminal(paneId);
  }

  const term = new Terminal({
    cols,
    rows,
    scrollback: 5000,
    cursorBlink: true,
    fontSize: 12,
    lineHeight: 1.15,
    fontFamily: monoFontFamily(),
    theme: TERMINAL_THEME
  });
  const fit = new FitAddon();
  term.loadAddon(fit);
  // Hipotesis del bloqueo de la ventana: xterm 5.5 atiende `CSI n b` (repetir el ultimo caracter) reservando n celdas y
  // repitiendo n veces de forma sincrona, sin tope. Solo se observa (devuelve false: xterm sigue con el suyo) y, si n es
  // absurdo, se anota y se guarda el rastro AHORA, porque despues la pagina puede no volver a ejecutar nada.
  term.parser?.registerCsiHandler?.({ final: 'b' }, (params) => {
    const first = Array.isArray(params?.[0]) ? params[0][0] : params?.[0];
    const n = Number(first) || 0;
    if (n >= BIG_REPEAT_COUNT) {
      noteTrail('term.rep.big', { pane: paneId, n });
      flushTrail();
    }
    return false;
  });

  // Hipotesis del cuelgue: la ventana se bloqueaba al mover el raton sobre una TUI que pide seguimiento de «cualquier
  // movimiento» (?1003h). Con la bandera, xterm nunca llega a activarlo: no manda informes de raton y la TUI no los recibe.
  if (mouseTrackingDisabled()) {
    term.parser?.registerCsiHandler?.({ prefix: '?', final: 'h' }, (params) => {
      const modes = (params || []).map((p) => Number(Array.isArray(p) ? p[0] : p));
      if (modes.length === 0 || !modes.every((m) => MOUSE_TRACKING_MODES.has(m))) return false;
      noteTrail('term.mouse.off', { pane: paneId, mode: modes[0], bytes: 1 });
      return true;
    });
  }

  // Observador de modos DEC privados (foco ?1004, pegado ?2004, pantalla alterna ?1049, raton...): solo anota que pide la TUI
  // de cada panel y deja pasar todo a xterm (devuelve false). Se registra DESPUES del filtro A/B para que corra primero.
  const modes = new Set();
  ['h', 'l'].forEach((final) => {
    term.parser?.registerCsiHandler?.({ prefix: '?', final }, (params) => {
      (params || []).forEach((p) => {
        const mode = Number(Array.isArray(p) ? p[0] : p);
        if (!Number.isFinite(mode)) return;
        if (final === 'h') modes.add(mode);
        else modes.delete(mode);
        noteTrail('term.mode', { pane: paneId, mode, on: final === 'h' ? 1 : 0 });
      });
      return false;
    });
  });

  const host = document.createElement('div');
  host.className = 'mcp-xterm-host';
  host.setAttribute('data-pane', paneId);

  const entry = {
    paneId,
    sessionId,
    term,
    fit,
    host,
    // Modos DEC privados que la TUI tiene pedidos ahora (diagnostico del cuelgue).
    modes,
    opened: false,
    disposed: false,
    // Siguiente seq que se pide a pty_poll_output (cursor de lectura de esta sesion).
    nextSeq: 0,
    // Ultima salida recibida o tecla enviada (ms); marca el ritmo del sondeo.
    lastActivityAt: 0,
    exitAnnounced: false,
    // Ultimo tamano conocido del PTY; evita llamar a pty_resize_pane si no cambio.
    ptySize: { cols, rows },
    // Lo fija el panel montado; abre el dialogo de confirmacion de URL externa.
    onOpenUrl: null,
    // Diagnostico (guardian de la ventana): cuanto entra y sale y que se envio al PTY por ultima vez.
    stats: { inputEvents: 0, inputBytes: 0, outputBytes: 0, outputWrites: 0, lastInputs: [] }
  };
  if (!linkDetectionDisabled()) term.registerLinkProvider(
      createUrlLinkProvider(term, (url) => entry.onOpenUrl?.(url), (info) => noteTrail('term.links', { pane: paneId, ...info, bytes: 1 }))
    );
  entries.set(paneId, entry);
  noteTrail('term.acquire', { pane: paneId, cols, rows });
  return entry;
}

export function getTerminalEntry(paneId) {
  return entries.get(paneId) || null;
}

/** Cuelga el elemento de la terminal en `container` (y la abre la primera vez). */
export function attachTerminal(entry, container) {
  if (!entry || entry.disposed || !container) return;
  if (entry.host.parentNode !== container) container.appendChild(entry.host);
  if (!entry.opened) {
    entry.term.open(entry.host);
    entry.opened = true;
  }
  noteTrail('term.attach', { pane: entry.paneId });
}

/** Saca el elemento de la terminal del DOM sin destruir la instancia. */
export function detachTerminal(entry, container) {
  if (!entry) return;
  if (entry.host.parentNode && (!container || entry.host.parentNode === container)) {
    entry.host.parentNode.removeChild(entry.host);
    noteTrail('term.detach', { pane: entry.paneId });
  }
}

export function disposeTerminal(paneId) {
  const entry = entries.get(paneId);
  if (!entry) return;
  entries.delete(paneId);
  noteTrail('term.dispose', { pane: paneId });
  entry.disposed = true;
  entry.onOpenUrl = null;
  detachTerminal(entry);
  try {
    entry.term.dispose();
  } catch {
    // La instancia ya estaba destruida.
  }
}

export function disposeAllTerminals() {
  Array.from(entries.keys()).forEach(disposeTerminal);
}

// Mensajes discretos escritos DENTRO de la terminal (gris tenue, en su propia linea).
const DIM = '\x1b[2m';
const RESET = '\x1b[0m';

export function writeTerminalNotice(entry, message) {
  if (!entry || entry.disposed) return;
  entry.term.write(`\r\n${DIM}[${message}]${RESET}\r\n`);
}


const MAX_LAST_INPUTS = 20;
const MAX_INPUT_PREVIEW = 48;

function escapeControls(text) {
  return String(text ?? '').replace(/[\u0000-\u001f\u007f]/g, (c) => `\\x${c.charCodeAt(0).toString(16).padStart(2, '0')}`);
}

/** Anota una entrada enviada al PTY por este panel (teclas, pegado o respuestas automaticas del emulador). */
export function noteTerminalInput(entry, data) {
  const stats = entry?.stats;
  if (!stats) return;
  stats.inputEvents += 1;
  stats.inputBytes += String(data ?? '').length;
  noteTrail('term.in', { pane: entry.paneId, bytes: String(data ?? '').length });
  stats.lastInputs.push(escapeControls(data).slice(0, MAX_INPUT_PREVIEW));
  if (stats.lastInputs.length > MAX_LAST_INPUTS) stats.lastInputs.shift();
}

/** Anota salida escrita en el emulador de este panel. */
export function noteTerminalOutput(entry, bytes) {
  const stats = entry?.stats;
  if (!stats) return;
  stats.outputWrites += 1;
  stats.outputBytes += Number(bytes) || 0;
  noteTrail('term.out', { pane: entry.paneId, bytes: Number(bytes) || 0 });
}

/** Instantanea de cada terminal para el informe del guardian. Nunca lanza. */
export function collectTerminalDiagnostics() {
  const out = [];
  entries.forEach((entry, paneId) => {
    try {
      const buffer = entry.term?.buffer?.active;
      out.push({
        paneId,
        cols: entry.term?.cols,
        rows: entry.term?.rows,
        bufferLines: buffer ? buffer.length : null,
        domNodes: entry.host ? entry.host.getElementsByTagName('*').length : null,
        disposed: Boolean(entry.disposed),
        ...entry.stats
      });
    } catch {
      out.push({ paneId, error: true });
    }
  });
  return out;
}
