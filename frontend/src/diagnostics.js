import { collectTerminalDiagnostics } from './components/terminals/terminalRegistry';
import { flushTrail, recentTrail, sendPreviousTrail, startBeacon } from './diagnosticsTrail';
import { installDevErrorHook } from './devErrors';

/**
 * Expone `window.__mcp2pDiag()` para el guardian de la ventana (backend): al desbordarse la memoria pide este resumen
 * (montón de JS, nodos del DOM y, por terminal, cuanta entrada/salida paso, sus nodos y las ultimas secuencias enviadas
 * al PTY, y el rastro de los ultimos eventos de la pagina).
 * Tambien manda al backend, una sola vez al cargar, el rastro guardado por la pagina anterior (si el guardian la recargo).
 * No lanza nunca.
 */
export function installDiagnostics() {
  installDevErrorHook(); // solo actua con ?dev_mode=1
  window.__mcp2pDiag = () => {
    const mem = typeof performance !== 'undefined' ? performance.memory : null;
    flushTrail();
    return {
      at: Date.now(),
      jsHeapMB: mem ? Math.round(mem.usedJSHeapSize / 1048576) : null,
      domNodes: document.getElementsByTagName('*').length,
      terminals: collectTerminalDiagnostics(),
      trail: recentTrail(60)
    };
  };

  startBeacon(() => (typeof window !== 'undefined' && window.pywebview ? window.pywebview.api : null));

  const send = () => {
    if (window.pywebview && window.pywebview.api) sendPreviousTrail(window.pywebview.api);
  };
  if (window.pywebview && window.pywebview.api) send();
  else window.addEventListener('pywebviewready', send, { once: true });
}
