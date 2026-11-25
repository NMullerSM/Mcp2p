import { describe, it, expect } from 'vitest';
import { createTerminalInputFilter, classifyTerminalInput } from './terminalInputFilter';

describe('classifyTerminalInput', () => {
  it('distingue el movimiento del ratón, la rueda y el resto', () => {
    expect(classifyTerminalInput('\x1b[<35;12;7M')).toBe('mouse-motion');
    expect(classifyTerminalInput('\x1b[<32;12;7M')).toBe('mouse-motion'); // arrastre
    expect(classifyTerminalInput('\x1b[<64;12;7M')).toBe('mouse-wheel');
    expect(classifyTerminalInput('\x1b[<0;12;7M')).toBe('other'); // clic
    expect(classifyTerminalInput('a')).toBe('other');
    expect(classifyTerminalInput('\x1b[I')).toBe('other');
  });
});

describe('createTerminalInputFilter', () => {
  it('deja pasar siempre lo que teclea el humano, los clics y el foco', () => {
    const f = createTerminalInputFilter({ now: () => 0 });
    for (const data of ['a', 'hola\r', '\x1b[<0;5;5M', '\x1b[<0;5;5m', '\x1b[I', '\x1b[O', '\x1b[A']) {
      expect(f.allow(data)).toBe(true);
    }
  });

  it('limita el movimiento del ratón a uno cada 100 ms', () => {
    let t = 0;
    const f = createTerminalInputFilter({ now: () => t });
    const sent = [];
    for (let i = 0; i < 100; i += 1) {
      t = i * 10; // 100 movimientos por segundo
      if (f.allow('\x1b[<35;10;10M')) sent.push(t);
    }
    expect(sent.length).toBeLessThanOrEqual(10);
    expect(sent.length).toBeGreaterThanOrEqual(9);
  });

  it('limita la rueda a 20 por segundo y cuenta lo descartado', () => {
    let t = 0;
    const f = createTerminalInputFilter({ now: () => t });
    let allowed = 0;
    for (let i = 0; i < 100; i += 1) {
      t = i * 10;
      if (f.allow('\x1b[<64;10;10M')) allowed += 1;
    }
    expect(allowed).toBeLessThanOrEqual(20);
    expect(f.dropped()).toBe(100 - allowed);
  });
});
