import { describe, expect, it } from 'vitest';
import { safeLocalPath } from './safeUrl';

describe('safeLocalPath', () => {
  it('keeps same-origin paths', () => {
    expect(safeLocalPath('/exams/', '/x')).toBe('/exams/');
    expect(safeLocalPath('/exams/gate?year=2026', '/x')).toBe('/exams/gate?year=2026');
  });
  it('rejects anything that could leave the origin', () => {
    for (const bad of ['//evil.example', '//evil.example/exams/', '/\\evil.example', 'http://evil.example', 'https://evil.example/', 'javascript:alert(1)', 'exams/', '', '/ex ams', '/exams/\n//evil', undefined, null, 5]) {
      expect(safeLocalPath(bad, '/x'), String(bad)).toBe('/x');
    }
  });
});
