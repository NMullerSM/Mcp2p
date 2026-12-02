// @vitest-environment jsdom
import { describe, it, expect, afterEach, vi } from 'vitest';
import { installDevErrorHook, MAX_DEV_ERRORS } from './devErrors';

const originalConsoleError = console.error;

afterEach(() => {
  console.error = originalConsoleError;
  delete window.__mcp2pDevErrors;
  delete window.__mcp2pDevErrorsInstalled;
  window.history.pushState({}, '', '/');
});

describe('gancho de errores del modo de pruebas', () => {
  it('sin dev_mode=1 no instala nada ni toca console.error', () => {
    const before = console.error;
    expect(installDevErrorHook()).toBe(false);
    expect(window.__mcp2pDevErrors).toBeUndefined();
    expect(console.error).toBe(before);
  });

  it('con dev_mode=1 guarda console.error, errores y promesas rechazadas, y sigue llamando al original', () => {
    window.history.pushState({}, '', '/?dev_mode=1');
    const spy = vi.fn();
    console.error = spy;
    expect(installDevErrorHook()).toBe(true);
    console.error('algo', 'fallo', 42);
    window.dispatchEvent(new ErrorEvent('error', { message: 'Boom', filename: 'app.js', lineno: 7 }));
    const rejection = new Event('unhandledrejection');
    rejection.reason = new Error('rechazo');
    window.dispatchEvent(rejection);
    expect(spy).toHaveBeenCalledWith('algo', 'fallo', 42);
    const texts = window.__mcp2pDevErrors.map((e) => e.text);
    expect(texts).toEqual(['algo fallo 42', 'Boom', 'Error: rechazo']);
    expect(window.__mcp2pDevErrors.map((e) => e.source)).toEqual(['console-api', 'javascript', 'javascript']);
    expect(window.__mcp2pDevErrors[1]).toMatchObject({ url: 'app.js', line: 7 });
  });

  it('es idempotente: instalarlo dos veces no duplica el registro', () => {
    window.history.pushState({}, '', '/?dev_mode=1');
    installDevErrorHook();
    installDevErrorHook();
    console.error('una vez');
    expect(window.__mcp2pDevErrors.filter((e) => e.text === 'una vez')).toHaveLength(1);
  });

  it('tiene tope y descarta lo mas antiguo', () => {
    window.history.pushState({}, '', '/?dev_mode=1');
    installDevErrorHook();
    for (let i = 0; i < MAX_DEV_ERRORS + 25; i += 1) console.error(`e${i}`);
    expect(window.__mcp2pDevErrors).toHaveLength(MAX_DEV_ERRORS);
    expect(window.__mcp2pDevErrors[0].text).toBe('e25');
  });

  it('recorta los textos largos y no lanza con argumentos raros', () => {
    window.history.pushState({}, '', '/?dev_mode=1');
    installDevErrorHook();
    const circular = {};
    circular.self = circular;
    expect(() => console.error('x'.repeat(5000), circular, undefined, null)).not.toThrow();
    expect(window.__mcp2pDevErrors[0].text.length).toBeLessThanOrEqual(501);
  });
});
