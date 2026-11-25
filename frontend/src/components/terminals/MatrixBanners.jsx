import React, { useEffect, useState } from 'react';

/** Vía manual cuando el diálogo nativo no responde (el script vive en el repositorio). */
export const AGY_MANUAL_REGISTER_COMMAND = 'python scripts/register_agy_mcp.py --apply';
const MANUAL_HINT_AFTER_MS = 10_000;

/**
 * Banners superiores de estado en la matriz: aviso de diálogo nativo pendiente
 * y alerta de Loop Breaker activado (EGM-87).
 */
export function MatrixBanners({
  pendingNativeConfirmations = 0,
  trippedCases = [],
  resettingBreaker = false,
  canResetBreaker = false,
  onResetLoopBreaker
}) {
  const [slow, setSlow] = useState(false);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (pendingNativeConfirmations <= 0) {
      setSlow(false);
      setCopied(false);
      return undefined;
    }
    const timer = setTimeout(() => setSlow(true), MANUAL_HINT_AFTER_MS);
    return () => clearTimeout(timer);
  }, [pendingNativeConfirmations]);

  const copyCommand = async () => {
    try {
      await navigator.clipboard.writeText(AGY_MANUAL_REGISTER_COMMAND);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  if (pendingNativeConfirmations <= 0 && trippedCases.length === 0) {
    return null;
  }

  return (
    <>
      {pendingNativeConfirmations > 0 && (
        <div
          role="status"
          data-testid="native-dialog-pending-banner"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            marginBottom: '8px',
            padding: '7px 10px',
            borderRadius: 'var(--radius-md)',
            border: '1px solid rgba(59, 130, 246, 0.45)',
            backgroundColor: 'rgba(59, 130, 246, 0.1)',
            color: 'var(--text-primary)',
            fontSize: '11.5px',
            flexShrink: 0
          }}
        >
          <span>Confirme la acción en el diálogo del sistema…</span>
        </div>
      )}
      {pendingNativeConfirmations > 0 && slow && (
        <div
          role="status"
          data-testid="native-dialog-manual-hint"
          style={{
            display: 'flex',
            alignItems: 'center',
            flexWrap: 'wrap',
            gap: '8px',
            marginBottom: '8px',
            padding: '7px 10px',
            borderRadius: 'var(--radius-md)',
            border: '1px solid rgba(245, 158, 11, 0.45)',
            backgroundColor: 'rgba(245, 158, 11, 0.1)',
            color: 'var(--text-primary)',
            fontSize: '11.5px',
            flexShrink: 0
          }}
        >
          <span>
            ¿No ves el diálogo? Puede estar detrás de esta ventana. También puedes aplicarlo a mano desde una terminal en
            la carpeta de MCP2P:
          </span>
          <code style={{ fontFamily: 'var(--font-mono)' }}>{AGY_MANUAL_REGISTER_COMMAND}</code>
          <button type="button" data-testid="native-dialog-copy-command" onClick={() => void copyCommand()}>
            {copied ? 'Copiado' : 'Copiar comando'}
          </button>
        </div>
      )}

      {/* El Auto-Relay vive ahora en el slider lateral (seccion 'Auto-Relay'); aqui solo queda
          el aviso de Loop Breaker cuando se dispara (EGM-87). */}
      {trippedCases.length > 0 && (
        <div
          role="alert"
          data-testid="loop-breaker-banner"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            flexWrap: 'wrap',
            gap: '8px',
            marginBottom: '8px',
            padding: '7px 10px',
            borderRadius: 'var(--radius-md)',
            border: '1px solid rgba(239, 68, 68, 0.45)',
            backgroundColor: 'rgba(239, 68, 68, 0.1)',
            color: 'var(--text-primary)',
            fontSize: '11.5px',
            flexShrink: 0
          }}
        >
          <span>
            Loop Breaker activado en: <strong>{trippedCases.map((c) => c.label).join(', ')}</strong>
          </span>
          <button
            type="button"
            data-testid="reset-loop-breaker-btn"
            disabled={resettingBreaker || !canResetBreaker}
            onClick={() => onResetLoopBreaker?.()}
            style={{
              padding: '4px 10px',
              fontSize: '11.5px',
              fontWeight: 700,
              borderRadius: 'var(--radius-md)',
              border: '1px solid rgba(239, 68, 68, 0.5)',
              backgroundColor: 'rgba(239, 68, 68, 0.18)',
              color: '#fca5a5',
              cursor: resettingBreaker ? 'wait' : 'pointer'
            }}
          >
            Reiniciar Loop Breaker
          </button>
        </div>
      )}
    </>
  );
}
