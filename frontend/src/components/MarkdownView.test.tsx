import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MarkdownView } from './MarkdownView';

const html = (md: string) => render(<MarkdownView content={md} />).container;

describe('MarkdownView edge cases', () => {
  it('compact separator :-: and single dash are tables', () => {
    expect(html('| a | b |\n|:-:|-|\n| 1 | 2 |').querySelector('table')).toBeTruthy();
  });
  it('header/separator column mismatch is not a table', () => {
    expect(html('a | b | c\n--- | ---\n1 | 2 | 3').querySelector('table')).toBeNull();
  });
  it('snake_case identifiers are not italicised', () => {
    const c = html('| col |\n|---|\n| provider_telemetry and fresh_chat_per_topic |');
    expect(c.querySelector('em')).toBeNull();
    expect(c.textContent).toContain('provider_telemetry and fresh_chat_per_topic');
  });
  it('snake_case in plain prose is not italicised', () => {
    const c = html('Set fresh_chat_per_topic and keep_context to true');
    expect(c.querySelector('em')).toBeNull();
    expect(c.textContent).toContain('fresh_chat_per_topic and keep_context');
  });
  it('real _emphasis_ still works', () => {
    expect(html('this is _really_ good').querySelector('em')?.textContent).toBe('really');
  });
  it('an unbalanced backtick in one cell does not swallow the other cells', () => {
    const c = html('| a | b | c |\n|---|---|---|\n| `x | y | z |');
    const tds = [...c.querySelectorAll('tbody td')].map((t) => t.textContent);
    expect(tds).toEqual(['`x', 'y', 'z']);
  });
  it('header cells carry scope=col', () => {
    expect(html('| a |\n|---|\n| 1 |').querySelector('th')?.getAttribute('scope')).toBe('col');
  });
  it('javascript: links in cells stay inert', () => {
    const c = html('| a |\n|---|\n| [x](javascript:alert(1)) |');
    expect(c.querySelector('a')).toBeNull();
  });
  it('table directly after a paragraph and inside code fence', () => {
    expect(html('Intro\n| a | b |\n|---|---|\n| 1 | 2 |').querySelector('table')).toBeTruthy();
    expect(html('```\n| a | b |\n|---|---|\n```').querySelector('table')).toBeNull();
  });
  it('CRLF input', () => {
    expect(html('| a | b |\r\n|---|---|\r\n| 1 | 2 |\r\n').querySelectorAll('td').length).toBe(2);
  });
});
