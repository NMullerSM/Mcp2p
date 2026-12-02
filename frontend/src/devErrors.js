import { isDevModeUrl } from './devMode';

export const MAX_DEV_ERRORS = 200;
const MAX_TEXT = 500;

function clip(value) {
  const text = String(value);
  return text.length > MAX_TEXT ? `${text.slice(0, MAX_TEXT)}…` : text;
}

function describe(arg) {
  if (arg instanceof Error) return arg.stack ? clip(arg.stack.split('\n')[0]) : `${arg.name}: ${arg.message}`;
  if (arg !== null && typeof arg === 'object') {
    try {
      return JSON.stringify(arg);
    } catch {
      return '[objeto]';
    }
  }
  return String(arg);
}

/**
 * Solo en modo pruebas (`?dev_mode=1`): guarda en `window.__mcp2pDevErrors` los errores de la pagina para que el devkit los lea
 * por el puente autenticado (`ui.console_errors`). Fuera del modo pruebas no instala nada ni toca `console.error`.
 */
export function installDevErrorHook() {
  if (!isDevModeUrl() || window.__mcp2pDevErrorsInstalled) return Boolean(window.__mcp2pDevErrorsInstalled);
  window.__mcp2pDevErrorsInstalled = true;
  window.__mcp2pDevErrors = [];
  const push = (entry) => {
    window.__mcp2pDevErrors.push(entry);
    if (window.__mcp2pDevErrors.length > MAX_DEV_ERRORS) window.__mcp2pDevErrors.shift();
  };

  const original = console.error;
  console.error = (...args) => {
    try {
      push({ text: clip(args.map(describe).join(' ')), source: 'console-api' });
    } catch {
      // El registro nunca debe romper la pagina.
    }
    return original.apply(console, args);
  };
  window.addEventListener('error', (event) => {
    push({ text: clip(event.message || describe(event.error)), source: 'javascript', url: event.filename || undefined, line: event.lineno || undefined });
  });
  window.addEventListener('unhandledrejection', (event) => {
    push({ text: clip(describe(event.reason)), source: 'javascript' });
  });
  return true;
}
