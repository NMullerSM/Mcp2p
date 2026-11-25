/**
 * Filtro de la entrada que el EMULADOR genera sola hacia el PTY (informes de ratón de las TUI que activan el seguimiento).
 * Medido (2026-11-25, app real con 3 CLIs): el foco y la rueda sobre un panel producian ~16 escrituras/s y cada una
 * aceleraba el sondeo de salida (de ~10 a ~58 llamadas/s); un informe real del guardian mostro ~10 escrituras/s previas
 * al desbordamiento de la ventana. El movimiento del ratón sin botón solo sirve para efectos de «hover»: se limita.
 * Lo que teclea el humano, los clics y el foco no se tocan nunca.
 */
const MOTION_RE = /^\x1b\[<3[2-5];\d+;\d+[Mm]$/;
const WHEEL_RE = /^\x1b\[<6[4-7];\d+;\d+[Mm]$/;

export function classifyTerminalInput(data) {
  const text = String(data ?? '');
  if (MOTION_RE.test(text)) return 'mouse-motion';
  if (WHEEL_RE.test(text)) return 'mouse-wheel';
  return 'other';
}

const MIN_GAP_MS = { 'mouse-motion': 100, 'mouse-wheel': 50 };

export function createTerminalInputFilter({ now = () => Date.now() } = {}) {
  const last = { 'mouse-motion': -Infinity, 'mouse-wheel': -Infinity };
  let droppedCount = 0;
  return {
    allow(data) {
      const kind = classifyTerminalInput(data);
      const gap = MIN_GAP_MS[kind];
      if (!gap) return true;
      const t = now();
      if (t - last[kind] < gap) {
        droppedCount += 1;
        return false;
      }
      last[kind] = t;
      return true;
    },
    dropped: () => droppedCount
  };
}
