// @vitest-environment jsdom
import { describe, it, expect, afterEach } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import React from 'react';
import { DevModeBanner, isDevModeUrl } from './DevModeBanner';

afterEach(() => {
  cleanup();
  window.history.pushState({}, '', '/');
});

describe('isDevModeUrl', () => {
  it('es verdadero solo con dev_mode=1, solo o junto a otras banderas', () => {
    expect(isDevModeUrl('?dev_mode=1')).toBe(true);
    expect(isDevModeUrl('?term_links=off&dev_mode=1')).toBe(true);
    expect(isDevModeUrl('?dev_mode=0')).toBe(false);
    expect(isDevModeUrl('?dev_mode=true')).toBe(false);
    expect(isDevModeUrl('')).toBe(false);
  });

  it('lee la direccion actual por defecto', () => {
    window.history.pushState({}, '', '/?dev_mode=1');
    expect(isDevModeUrl()).toBe(true);
  });
});

describe('DevModeBanner', () => {
  it('muestra el aviso de modo de pruebas cuando la direccion lleva dev_mode=1', () => {
    window.history.pushState({}, '', '/?dev_mode=1');
    render(<DevModeBanner />);
    const banner = screen.getByRole('status');
    expect(banner.textContent).toContain('MODO DE PRUEBAS');
    expect(banner.textContent).toContain('instancia aislada');
  });

  it('no renderiza nada sin la bandera', () => {
    const { container } = render(<DevModeBanner />);
    expect(container.firstChild).toBeNull();
    expect(screen.queryByRole('status')).toBeNull();
  });
});
