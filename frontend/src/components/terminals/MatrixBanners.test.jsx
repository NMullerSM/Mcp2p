// @vitest-environment jsdom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import React from 'react';
import { MatrixBanners, AGY_MANUAL_REGISTER_COMMAND } from './MatrixBanners';

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('MatrixBanners · diálogo del sistema pendiente', () => {
  it('muestra el aviso enseguida y la vía manual solo si el diálogo tarda', () => {
    render(<MatrixBanners pendingNativeConfirmations={1} />);
    expect(screen.getByTestId('native-dialog-pending-banner').textContent).toContain('diálogo del sistema');
    expect(screen.queryByTestId('native-dialog-manual-hint')).toBeNull();
    act(() => {
      vi.advanceTimersByTime(10_500);
    });
    const hint = screen.getByTestId('native-dialog-manual-hint');
    expect(hint.textContent).toContain('detrás de esta ventana');
    expect(hint.textContent).toContain(AGY_MANUAL_REGISTER_COMMAND);
  });

  it('copia el comando manual al portapapeles', async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    render(<MatrixBanners pendingNativeConfirmations={1} />);
    act(() => {
      vi.advanceTimersByTime(10_500);
    });
    await act(async () => {
      fireEvent.click(screen.getByTestId('native-dialog-copy-command'));
    });
    expect(writeText).toHaveBeenCalledWith(AGY_MANUAL_REGISTER_COMMAND);
  });

  it('al resolverse el diálogo desaparece todo', () => {
    const { rerender } = render(<MatrixBanners pendingNativeConfirmations={1} />);
    act(() => {
      vi.advanceTimersByTime(10_500);
    });
    rerender(<MatrixBanners pendingNativeConfirmations={0} />);
    expect(screen.queryByTestId('native-dialog-pending-banner')).toBeNull();
    expect(screen.queryByTestId('native-dialog-manual-hint')).toBeNull();
  });
});
