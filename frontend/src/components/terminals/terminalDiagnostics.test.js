// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach } from 'vitest';
import { acquireTerminal, disposeAllTerminals, noteTerminalInput, noteTerminalOutput, collectTerminalDiagnostics } from './terminalRegistry';
import { installDiagnostics } from '../../diagnostics';
import { recentTrail, resetTrail } from '../../diagnosticsTrail';
import { Terminal } from './xtermTestDouble';

vi.mock('@xterm/xterm', () => import('./xtermTestDouble'));
vi.mock('@xterm/addon-fit', () => import('./xtermTestDouble'));

afterEach(() => {
  disposeAllTerminals();
  delete window.__mcp2pDiag;
});

describe('diagnóstico de terminales', () => {
  it('cuenta la entrada y la salida de cada panel y guarda las últimas secuencias enviadas, escapadas', () => {
    const entry = acquireTerminal('pane_2', { sessionId: 's1', cols: 80, rows: 24 });
    noteTerminalInput(entry, '\x1b[<35;12;7M'); // movimiento de ratón
    noteTerminalInput(entry, '\x1b[I'); // foco
    noteTerminalInput(entry, 'a');
    noteTerminalOutput(entry, 1200);
    noteTerminalOutput(entry, 300);
    const [t] = collectTerminalDiagnostics();
    expect(t).toMatchObject({ paneId: 'pane_2', inputEvents: 3, inputBytes: 15, outputBytes: 1500, outputWrites: 2 });
    expect(typeof t.domNodes).toBe('number');
    expect(t.lastInputs).toEqual(['\\x1b[<35;12;7M', '\\x1b[I', 'a']);
  });

  it('la lista de últimas entradas tiene tope y recorta las largas', () => {
    const entry = acquireTerminal('pane_1', { sessionId: 's1' });
    for (let i = 0; i < 50; i += 1) noteTerminalInput(entry, `x${i}`);
    noteTerminalInput(entry, 'y'.repeat(500));
    const [t] = collectTerminalDiagnostics();
    expect(t.lastInputs.length).toBe(20);
    expect(t.lastInputs[19].length).toBeLessThanOrEqual(48);
  });

  it('window.__mcp2pDiag devuelve nodos del DOM, terminales y la hora', () => {
    acquireTerminal('pane_3', { sessionId: 's1' });
    installDiagnostics();
    const snap = window.__mcp2pDiag();
    expect(typeof snap.domNodes).toBe('number');
    expect(snap.terminals.map((t) => t.paneId)).toEqual(['pane_3']);
    expect(typeof snap.at).toBe('number');
  });

  it('anota en el rastro una cuenta enorme de «repetir carácter» (CSI n b) sin impedir que xterm la atienda', () => {
    resetTrail();
    const entry = acquireTerminal('pane_2', { sessionId: 's1' });
    const [handler] = entry.term.csiHandlers.b;
    expect(handler([30])).toBe(false); // una cuenta normal no deja marca
    expect(recentTrail().filter((e) => e.kind === 'term.rep.big')).toEqual([]);
    expect(handler([2147483647])).toBe(false); // false = xterm sigue con su manejador (solo se observa)
    expect(handler([[1500000000]])).toBe(false); // subparametros
    const marks = recentTrail().filter((e) => e.kind === 'term.rep.big');
    expect(marks.map((m) => [m.pane, m.n])).toEqual([['pane_2', 2147483647], ['pane_2', 1500000000]]);
    expect(Terminal.instances.length).toBeGreaterThan(0);
  });

  it('con ?term_mouse=off descarta los avisos de seguimiento de raton de la TUI (prueba A/B del cuelgue) y deja pasar el resto', () => {
    resetTrail();
    window.history.pushState({}, '', '/?term_mouse=off');
    try {
      const entry = acquireTerminal('pane_3', { sessionId: 's1' });
      const [handler] = entry.term.csiHandlers['?h'];
      expect(handler([1000])).toBe(true); // lo atiende el filtro: xterm no activa el seguimiento
      expect(handler([[1003]])).toBe(true);
      expect(handler([1006, 1002])).toBe(true); // solo modos de raton
      expect(handler([1049])).toBe(false); // pantalla alterna: lo atiende xterm
      expect(handler([25, 1000])).toBe(false); // mezcla: no se toca
      expect(recentTrail().filter((e) => e.kind === 'term.mouse.off').length).toBeGreaterThan(0);
    } finally {
      window.history.pushState({}, '', '/');
    }
  });

  it('sin la bandera nada se descarta: el observador de modos deja pasar todo a xterm', () => {
    const entry = acquireTerminal('pane_4', { sessionId: 's1' });
    entry.term.csiHandlers['?h'].forEach((handler) => {
      expect(handler([1003])).toBe(false);
      expect(handler([1004, 2004])).toBe(false);
    });
  });

  it('recuerda que modos DEC privados pide la TUI de cada panel (foco, pegado, raton, pantalla alterna) y deja rastro de cada cambio', () => {
    resetTrail();
    const entry = acquireTerminal('pane_5', { sessionId: 's1' });
    const set = (...modes) => entry.term.csiHandlers['?h'].forEach((h) => h(modes));
    const reset = (...modes) => entry.term.csiHandlers['?l'].forEach((h) => h(modes));
    set(1049);
    set(1004, 2004);
    set([1003]);
    expect(Array.from(entry.modes).sort((a, b) => a - b)).toEqual([1003, 1004, 1049, 2004]);
    reset(1003, 25);
    expect(Array.from(entry.modes).sort((a, b) => a - b)).toEqual([1004, 1049, 2004]);
    const crumbs = recentTrail().filter((e) => e.kind === 'term.mode' && e.pane === 'pane_5');
    expect(crumbs.map((e) => `${e.mode}:${e.on}`)).toEqual(['1049:1', '1004:1', '2004:1', '1003:1', '1003:0', '25:0']);
  });

  it('con ?term_links=off no se registra el proveedor de enlaces (prueba A/B del cuelgue) y por defecto si', () => {
    const sin = acquireTerminal('pane_6', { sessionId: 's1' });
    expect(sin.term.linkProviders.length).toBe(1);
    window.history.pushState({}, '', '/?term_links=off');
    try {
      const con = acquireTerminal('pane_7', { sessionId: 's1' });
      expect(con.term.linkProviders.length).toBe(0);
    } finally {
      window.history.pushState({}, '', '/');
    }
  });

  it('cada consulta del proveedor de enlaces deja un rastro con el panel y lo que leyo', () => {
    resetTrail();
    const entry = acquireTerminal('pane_8', { sessionId: 's1' });
    entry.term.lines = [{ isWrapped: false, translateToString: () => 'ver https://a.example/x' }];
    entry.term.linkProviders[0].provideLinks(1, () => {});
    const crumb = recentTrail().find((e) => e.kind === 'term.links' && e.pane === 'pane_8');
    expect(crumb).toMatchObject({ line: 1, rows: 1, found: 1 });
  });
});
