import React from 'react';
import { isDevModeUrl } from '../devMode';

export { isDevModeUrl };

/** Banda fija que avisa de que esta ventana es una instancia de pruebas aislada (no la app real). */
export function DevModeBanner() {
  if (!isDevModeUrl()) return null;
  return (
    <div
      role="status"
      style={{
        background: '#b45309',
        color: '#fff',
        textAlign: 'center',
        fontSize: 12,
        fontWeight: 700,
        letterSpacing: 0.4,
        padding: '3px 8px',
        flex: '0 0 auto'
      }}
    >
      MODO DE PRUEBAS — instancia aislada
    </div>
  );
}
