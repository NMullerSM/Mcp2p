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
});
