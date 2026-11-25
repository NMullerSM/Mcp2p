import { collectTerminalDiagnostics } from './components/terminals/terminalRegistry';

/**
 * Expone `window.__mcp2pDiag()` para el guardian de la ventana (backend): al desbordarse la memoria pide este resumen
 * (montón de JS, nodos del DOM y, por terminal, cuanta entrada/salida paso y las ultimas secuencias enviadas al PTY).
 * No guarda nada fuera de memoria y no lanza nunca.
 */
export function installDiagnostics() {
  window.__mcp2pDiag = () => {
    const mem = typeof performance !== 'undefined' ? performance.memory : null;
    return {
      at: Date.now(),
      jsHeapMB: mem ? Math.round(mem.usedJSHeapSize / 1048576) : null,
      domNodes: document.getElementsByTagName('*').length,
      terminals: collectTerminalDiagnostics()
    };
  };
}
