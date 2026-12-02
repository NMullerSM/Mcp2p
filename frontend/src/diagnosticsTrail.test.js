// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { noteTrail, recentTrail, resetTrail, flushTrail, takeStoredTrail, sendPreviousTrail, startBeacon, stopBeacon, flushBeacon } from './diagnosticsTrail';

beforeEach(() => {
  vi.useFakeTimers();
  window.localStorage.clear();
  resetTrail();
});

afterEach(() => {
  stopBeacon();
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

describe('baliza de la página', () => {
  it('manda al backend los eventos nuevos en lotes y no vuelve a llamar si no hay nada nuevo', () => {
    const api = { guardian_beacon: vi.fn().mockResolvedValue({ success: true }) };
    startBeacon(() => api);
    noteTrail('pane.pointerdown', { pane: 'pane_3', mouse: 'any' });
    noteTrail('term.resize', { pane: 'pane_3', cols: 55 });
    expect(api.guardian_beacon).not.toHaveBeenCalled();
    vi.advanceTimersByTime(250);
    expect(api.guardian_beacon).toHaveBeenCalledTimes(1);
    const [events] = api.guardian_beacon.mock.calls[0];
    expect(events.map((e) => e.kind)).toEqual(['pane.pointerdown', 'term.resize']);
    vi.advanceTimersByTime(1000);
    expect(api.guardian_beacon).toHaveBeenCalledTimes(1);
    noteTrail('pane.wheel', { pane: 'pane_3' });
    vi.advanceTimersByTime(250);
    expect(api.guardian_beacon).toHaveBeenCalledTimes(2);
  });

  it('un evento fundido con otro se manda una sola vez por lote con sus bytes acumulados', () => {
    const api = { guardian_beacon: vi.fn().mockResolvedValue({ success: true }) };
    startBeacon(() => api);
    noteTrail('term.out', { pane: 'pane_3', bytes: 10 });
    noteTrail('term.out', { pane: 'pane_3', bytes: 5 });
    vi.advanceTimersByTime(250);
    const [events] = api.guardian_beacon.mock.calls[0];
    expect(events).toHaveLength(1);
    expect(events[0]).toMatchObject({ kind: 'term.out', n: 2, bytes: 15 });
  });

  it('sin puente, con un puente que falla o sin iniciar, anotar nunca lanza', async () => {
    noteTrail('antes', { pane: 'p' });
    startBeacon(() => undefined);
    noteTrail('sin.puente', { pane: 'p' });
    vi.advanceTimersByTime(300);
    stopBeacon();
    const api = { guardian_beacon: vi.fn(() => { throw new Error('puente caido'); }) };
    startBeacon(() => api);
    noteTrail('puente.falla', { pane: 'p' });
    expect(() => vi.advanceTimersByTime(300)).not.toThrow();
    const rejecting = { guardian_beacon: vi.fn().mockRejectedValue(new Error('x')) };
    stopBeacon();
    startBeacon(() => rejecting);
    noteTrail('rechaza', { pane: 'p' });
    vi.advanceTimersByTime(300);
    await Promise.resolve();
    expect(rejecting.guardian_beacon).toHaveBeenCalledTimes(1);
  });

  it('flushBeacon manda lo pendiente al instante y no repite el envio del temporizador', () => {
    const api = { guardian_beacon: vi.fn().mockResolvedValue({ success: true }) };
    startBeacon(() => api);
    noteTrail('pane.pointerdown', { pane: 'pane_3' });
    expect(api.guardian_beacon).not.toHaveBeenCalled();
    flushBeacon();
    expect(api.guardian_beacon).toHaveBeenCalledTimes(1);
    expect(api.guardian_beacon.mock.calls[0][0].map((e) => e.kind)).toEqual(['pane.pointerdown']);
    vi.advanceTimersByTime(1000);
    expect(api.guardian_beacon).toHaveBeenCalledTimes(1);
    flushBeacon(); // sin nada nuevo no llama
    expect(api.guardian_beacon).toHaveBeenCalledTimes(1);
  });

  it('flushBeacon sin puente no lanza', () => {
    noteTrail('x.y', { pane: 'p' });
    expect(() => flushBeacon()).not.toThrow();
  });
});
