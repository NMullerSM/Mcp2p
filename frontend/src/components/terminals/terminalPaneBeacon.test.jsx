// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { act, cleanup, fireEvent, screen } from '@testing-library/react';
import { resetPaneSessionMemory } from './terminalModel';
import { recentTrail, resetTrail } from '../../diagnosticsTrail';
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
    expect(events.find((e) => e.kind === 'pane.mousemove').n).toBe(2);
  });

  it('cada ajuste de tamano deja un rastro con lo propuesto por fit y el tamano que tiene la terminal', async () => {
    renderMatrix(makeMatrixApi());
    await advance(1);
    fireEvent.click(screen.getByTestId('cli-open-claude'));
    await advance(1);
    expect(recentTrail().some((e) => e.kind === 'term.sync' && e.pane === 'pane_1' && 'dc' in e && 'c' in e)).toBe(true);
  });
});
