// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { act, cleanup, fireEvent, screen } from '@testing-library/react';
import { resetPaneSessionMemory } from './terminalModel';
import { recentTrail, resetTrail, startBeacon, stopBeacon } from '../../diagnosticsTrail';
import { Terminal } from './xtermTestDouble';
import { installResizeObserverDouble, makeMatrixApi, renderMatrix, resetTerminalTestState } from './terminalTestKit';

vi.mock('@xterm/xterm', () => import('./xtermTestDouble'));
vi.mock('@xterm/addon-fit', () => import('./xtermTestDouble'));

let ro;

beforeEach(() => {
  vi.useFakeTimers();
  ro = installResizeObserverDouble();
  resetTrail();
});

afterEach(() => {
  cleanup();
  ro.restore();
  vi.useRealTimers();
  resetTerminalTestState();
  resetPaneSessionMemory();
  resetTrail();
  vi.restoreAllMocks();
});

async function advance(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe('rastro de la interaccion con un panel (hipotesis del cuelgue con OpenCode)', () => {
  it('anota foco, clic, rueda y movimiento del raton con el panel, el CLI y el modo de raton de xterm', async () => {
    renderMatrix(makeMatrixApi());
    await advance(1);
    fireEvent.click(screen.getByTestId('cli-open-claude'));
    await advance(1);
    const pane = screen.getByTestId('terminal-pane-pane_1');
    const host = pane.querySelector('.mcp-xterm-host');
    resetTrail();

    fireEvent.pointerDown(host);
    fireEvent.focusIn(host);
    fireEvent.wheel(host);
    fireEvent.mouseMove(host);
    fireEvent.mouseMove(host);
    fireEvent.focusOut(host);

    const events = recentTrail().filter((e) => e.kind.startsWith('pane.'));
    expect(events.map((e) => e.kind)).toEqual([
      'pane.pointerdown',
      'pane.focusin',
      'pane.wheel',
      'pane.mousemove',
      'pane.focusout'
    ]);
    expect(events[0]).toMatchObject({ pane: 'pane_1', cli: 'claude' });
    expect('mouse' in events[0]).toBe(true);
    expect('modes' in events[0]).toBe(true);
    expect(events.find((e) => e.kind === 'pane.mousemove').n).toBe(2);
  });

  it('los eventos de interaccion llevan los modos DEC que la TUI del panel tiene activos', async () => {
    renderMatrix(makeMatrixApi());
    await advance(1);
    fireEvent.click(screen.getByTestId('cli-open-claude'));
    await advance(1);
    const host = screen.getByTestId('terminal-pane-pane_1').querySelector('.mcp-xterm-host');
    const term = Terminal.instances[Terminal.instances.length - 1];
    term.csiHandlers['?h'].forEach((h) => h([1004, 1003, 2004]));
    resetTrail();
    fireEvent.pointerDown(host);
    expect(recentTrail().find((e) => e.kind === 'pane.pointerdown').modes).toBe('1003,1004,2004');
  });

  it('cada ajuste de tamano deja un rastro con lo propuesto por fit y el tamano que tiene la terminal', async () => {
    renderMatrix(makeMatrixApi());
    await advance(1);
    fireEvent.click(screen.getByTestId('cli-open-claude'));
    await advance(1);
    expect(recentTrail().some((e) => e.kind === 'term.sync' && e.pane === 'pane_1' && 'dc' in e && 'c' in e)).toBe(true);
  });

  it('el primer contacto con un panel (clic, foco o puntero que llega de otro panel) se manda al backend al instante', async () => {
    renderMatrix(makeMatrixApi());
    await advance(1);
    fireEvent.click(screen.getByTestId('cli-open-claude'));
    await advance(1);
    const host = screen.getByTestId('terminal-pane-pane_1').querySelector('.mcp-xterm-host');
    const api = { guardian_beacon: vi.fn().mockResolvedValue({ success: true }) };
    startBeacon(() => api);
    try {
      fireEvent.pointerDown(host);
      expect(api.guardian_beacon).toHaveBeenCalledTimes(1);
      expect(api.guardian_beacon.mock.calls[0][0].some((e) => e.kind === 'pane.pointerdown' && e.pane === 'pane_1')).toBe(true);
      // Movimientos seguidos sobre el mismo panel NO fuerzan un envio por cada uno: van por el temporizador.
      fireEvent.mouseMove(host);
      fireEvent.mouseMove(host);
      fireEvent.mouseMove(host);
      expect(api.guardian_beacon.mock.calls.length).toBeLessThanOrEqual(2);
    } finally {
      stopBeacon();
    }
  });
});
