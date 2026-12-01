// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { noteTrail, recentTrail, resetTrail, flushTrail, takeStoredTrail, sendPreviousTrail } from './diagnosticsTrail';

beforeEach(() => {
  vi.useFakeTimers();
  window.localStorage.clear();
  resetTrail();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('rastro de la página', () => {
  it('funde eventos seguidos del mismo panel y tipo en uno con n y bytes acumulados', () => {
    noteTrail('term.out', { pane: 'pane_1', bytes: 100 });
    noteTrail('term.out', { pane: 'pane_1', bytes: 50 });
    noteTrail('term.out', { pane: 'pane_2', bytes: 7 });
    const trail = recentTrail();
    expect(trail).toHaveLength(2);
    expect(trail[0]).toMatchObject({ kind: 'term.out', pane: 'pane_1', n: 2, bytes: 150 });
  });

  it('no funde si pasa el plazo y tiene tope de 200 eventos', () => {
    noteTrail('term.out', { pane: 'pane_1', bytes: 1 });
    vi.advanceTimersByTime(400);
    noteTrail('term.out', { pane: 'pane_1', bytes: 1 });
    expect(recentTrail()).toHaveLength(2);
    for (let i = 0; i < 300; i += 1) noteTrail('term.acquire', { pane: `p${i}` });
    expect(recentTrail(1000)).toHaveLength(200);
    expect(recentTrail(1000).at(-1).pane).toBe('p299');
  });

  it('recorta los textos largos y solo guarda valores simples', () => {
    noteTrail('x', { pane: 'p', big: 'a'.repeat(500), obj: { a: 1 } });
    const [event] = recentTrail();
    expect(event.big.length).toBe(60);
    expect(typeof event.obj).toBe('string');
  });

  it('se guarda en localStorage cada segundo solo si cambió', () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem');
    noteTrail('term.acquire', { pane: 'pane_1' });
    expect(spy).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1100);
    expect(spy).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(3000);
    expect(spy).toHaveBeenCalledTimes(1);
    spy.mockRestore();
  });

  it('un localStorage roto no rompe la anotación', () => {
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('cuota');
    });
    expect(() => {
      noteTrail('term.acquire', { pane: 'pane_1' });
      flushTrail();
    }).not.toThrow();
    spy.mockRestore();
  });

  it('el rastro de la página anterior se toma una sola vez y solo si es reciente', () => {
    noteTrail('term.acquire', { pane: 'pane_1' });
    flushTrail();
    expect(takeStoredTrail()).toHaveLength(1);
    expect(takeStoredTrail()).toEqual([]);
    window.localStorage.setItem('mcp2p.trail.v1', JSON.stringify({ at: Date.now() - 10 * 60 * 1000, events: [{ kind: 'viejo' }] }));
    expect(takeStoredTrail()).toEqual([]);
  });

  it('manda el rastro previo al backend una sola vez', async () => {
    noteTrail('term.acquire', { pane: 'pane_1' });
    flushTrail();
    const api = { guardian_attach_page_trail: vi.fn().mockResolvedValue({ success: true }) };
    expect(await sendPreviousTrail(api)).toBe(true);
    expect(api.guardian_attach_page_trail).toHaveBeenCalledTimes(1);
    expect(await sendPreviousTrail(api)).toBe(false);
    expect(await sendPreviousTrail(null)).toBe(false);
  });
});
