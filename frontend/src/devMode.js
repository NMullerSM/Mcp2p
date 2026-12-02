/** `?dev_mode=1` en la direccion de la ventana: lo pone el backend solo en modo pruebas (devkit). */
export function isDevModeUrl(search) {
  try {
    const query = search === undefined ? window.location.search : search;
    return new URLSearchParams(query).get('dev_mode') === '1';
  } catch {
    return false;
  }
}
