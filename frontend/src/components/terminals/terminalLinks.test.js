import { describe, it, expect } from 'vitest';
import { createUrlLinkProvider, findUrlsInText } from './terminalLinks';

function fakeTerm(rows, cols = 20) {
  return {
    cols,
    buffer: {
      active: {
        length: rows.length,
        getLine: (i) => {
          const row = rows[i];
          if (!row) return undefined;
          return {
            isWrapped: Boolean(row.wrapped),
            translateToString: (trimRight) => (trimRight ? row.text.replace(/\s+$/, '') : row.text.padEnd(cols, ' '))
          };
        }
      }
    }
  };
}

function provide(term, y) {
  const opened = [];
  const provider = createUrlLinkProvider(term, (url) => opened.push(url));
  let links;
  provider.provideLinks(y, (found) => { links = found; });
  return { links, opened };
}

describe('findUrlsInText', () => {
  it('encuentra URLs sin la puntuacion final', () => {
    expect(findUrlsInText('ver https://a.example/x, y http://b.example.')).toEqual([
      { start: 4, end: 23, url: 'https://a.example/x' },
      { start: 27, end: 43, url: 'http://b.example' }
    ]);
    expect(findUrlsInText('sin enlaces')).toEqual([]);
    expect(findUrlsInText('https://.')).toEqual([]);
    expect(findUrlsInText('')).toEqual([]);
  });
});

describe('proveedor de enlaces de xterm', () => {
  it('devuelve el enlace con su rango (1-based) y activarlo solo pide abrirlo', () => {
    const term = fakeTerm([{ text: 'abre https://x.io/a hoy' }], 30);
    const { links, opened } = provide(term, 1);
    expect(links).toHaveLength(1);
    expect(links[0].text).toBe('https://x.io/a');
    expect(links[0].range).toEqual({ start: { x: 6, y: 1 }, end: { x: 19, y: 1 } });
    links[0].activate({}, links[0].text);
    expect(opened).toEqual(['https://x.io/a']); // el padre decide (dialogo de confirmacion)
  });

  it('una URL partida por el ancho del panel (filas envueltas) sigue siendo una sola', () => {
    const term = fakeTerm([
      { text: 'ir a https://example' },
      { text: '.com/login?x=1 fin', wrapped: true }
    ], 20);
    for (const y of [1, 2]) {
      const { links } = provide(term, y);
      expect(links).toHaveLength(1);
      expect(links[0].text).toBe('https://example.com/login?x=1');
      expect(links[0].range.start).toEqual({ x: 6, y: 1 });
      expect(links[0].range.end).toEqual({ x: 14, y: 2 });
    }
  });

  it('sin URL en la fila no devuelve enlaces, y sin buffer tampoco falla', () => {
    expect(provide(fakeTerm([{ text: 'nada que ver' }]), 1).links).toBeUndefined();
    expect(provide({ cols: 80 }, 1).links).toBeUndefined();
  });

  it('una URL de otra fila no se ofrece en esta', () => {
    const term = fakeTerm([{ text: 'https://uno.example' }, { text: 'texto normal' }], 30);
    expect(provide(term, 2).links).toBeUndefined();
  });
});

describe('estadistica de cada consulta del proveedor (traza del cuelgue)', () => {
  it('informa de la linea pedida, las filas recorridas, los caracteres leidos y los enlaces hallados', () => {
    const term = fakeTerm([
      { text: 'ver https://a.example/larg' },
      { text: 'o/x y mas', wrapped: true },
      { text: 'otra linea' }
    ]);
    const stats = [];
    const provider = createUrlLinkProvider(term, () => {}, (info) => stats.push(info));
    provider.provideLinks(2, () => {});
    expect(stats).toHaveLength(1);
    expect(stats[0]).toMatchObject({ line: 2, rows: 2, found: 1 });
    expect(stats[0].chars).toBeGreaterThan(20);
    expect(typeof stats[0].ms).toBe('number');
  });

  it('sin tercer argumento funciona igual', () => {
    const { links } = provide(fakeTerm([{ text: 'https://a.example' }]), 1);
    expect(links).toHaveLength(1);
  });
});

describe('el recorrido de filas envueltas siempre termina (pantalla alterna de xterm)', () => {
  // xterm devuelve una fila real para CUALQUIER indice en la pantalla alterna (lista circular sin comprobar limites).
  function circularTerm(count, cols = 20) {
    const line = { isWrapped: true, translateToString: () => 'x'.repeat(cols) };
    return { cols, buffer: { active: { length: count, getLine: () => line } } };
  }

  it('con todas las filas envueltas no da vueltas sin fin: lee a lo sumo las filas que hay', () => {
    const stats = [];
    const provider = createUrlLinkProvider(circularTerm(11), () => {}, (info) => stats.push(info));
    let called = false;
    provider.provideLinks(5, () => { called = true; });
    expect(called).toBe(true);
    expect(stats[0].rows).toBeLessThanOrEqual(11);
  });

  it('una linea logica larguisima se corta en un tope de filas, tambien al subir hacia su inicio', () => {
    const stats = [];
    const provider = createUrlLinkProvider(circularTerm(5000), () => {}, (info) => stats.push(info));
    provider.provideLinks(2500, () => {});
    expect(stats[0].rows).toBeLessThanOrEqual(64);
  });

  it('un panel normal con una URL partida en dos filas se sigue leyendo entera', () => {
    const term = fakeTerm([{ text: 'ver https://a.example/larg' }, { text: 'o/x y mas', wrapped: true }]);
    const { links } = provide(term, 1);
    expect(links).toHaveLength(1);
    expect(links[0].text).toBe('https://a.example/largo/x');
  });
});

