/**
 * Rastro de la pagina para el guardian de la ventana: un anillo en memoria con lo ultimo que hizo (escrituras a
 * terminales, montajes, redimensionados) que se guarda en localStorage cada segundo SOLO si cambio. Si la memoria de
 * la ventana se desborda y el guardian recarga la pagina, la pagina nueva manda ese rastro al backend UNA vez y queda
 * junto al informe (la pagina desbocada puede no contestar a tiempo, el rastro guardado si sobrevive).
 * Nunca lanza y nunca usa el puente mientras anota.
 */
const STORAGE_KEY = 'mcp2p.trail.v1';
const MAX_EVENTS = 200;
const COALESCE_MS = 250;
const FLUSH_MS = 1000;
const MAX_AGE_MS = 5 * 60 * 1000;
const MAX_TEXT = 60;

let ring = [];
let dirty = false;
let timer = null;

function scalar(value) {
  if (value === null || value === undefined || typeof value === 'number' || typeof value === 'boolean') return value;
  return String(value).slice(0, MAX_TEXT);
}

/** Anota un evento. Eventos seguidos del mismo tipo y panel se funden en uno (`n` y `bytes` acumulados). */
export function noteTrail(kind, data = {}) {
  try {
    const now = Date.now();
    const last = ring[ring.length - 1];
    if (last && last.kind === kind && last.pane === data.pane && now - last.t < COALESCE_MS && typeof data.bytes === 'number') {
      last.n = (last.n || 1) + 1;
      last.bytes = (last.bytes || 0) + data.bytes;
      last.t = now;
    } else {
      const event = { t: now, kind: String(kind).slice(0, 40) };
      Object.entries(data).forEach(([k, v]) => {
        event[String(k).slice(0, 24)] = scalar(v);
      });
      ring.push(event);
      if (ring.length > MAX_EVENTS) ring.shift();
    }
    dirty = true;
    scheduleFlush();
  } catch {
    // Anotar nunca debe romper la pagina.
  }
}

export function recentTrail(limit = 60) {
  return ring.slice(-limit);
}

export function resetTrail() {
  ring = [];
  dirty = false;
  if (timer) clearTimeout(timer);
  timer = null;
}

function scheduleFlush() {
  if (timer) return;
  timer = setTimeout(() => {
    timer = null;
    flushTrail();
  }, FLUSH_MS);
}

export function flushTrail() {
  if (!dirty) return;
  dirty = false;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify({ at: Date.now(), events: ring }));
  } catch {
    // Sin almacenamiento (ventana privada, cuota): el rastro en memoria sigue valiendo para el diagnostico en vivo.
  }
}

/** Rastro guardado por la pagina anterior si es reciente; lo borra para no reenviarlo. */
export function takeStoredTrail(now = Date.now()) {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    window.localStorage.removeItem(STORAGE_KEY);
    if (!raw) return [];
    const stored = JSON.parse(raw);
    if (!stored || !Array.isArray(stored.events) || now - Number(stored.at) > MAX_AGE_MS) return [];
    return stored.events;
  } catch {
    return [];
  }
}

/** Manda al backend el rastro de la pagina anterior (una sola llamada; el backend lo descarta si no hay informe reciente). */
export async function sendPreviousTrail(api) {
  const events = takeStoredTrail();
  if (!events.length || !api || typeof api.guardian_attach_page_trail !== 'function') return false;
  try {
    await api.guardian_attach_page_trail(events);
    return true;
  } catch {
    return false;
  }
}
