import { Fragment, memo, useState } from 'react';
import { Check, Copy } from 'lucide-react';

const SAFE_URL = /^(https?:\/\/|mailto:)/i;
const TABLE_SEP_CELL = /^:?-+:?$/;

function splitTableRow(line: string, codeAware = true): string[] {
  const raw = line.trim();
  const inner = raw.startsWith('|') ? raw.slice(1) : raw;
  const trimmed = inner.endsWith('|') && !inner.endsWith('\\|') ? inner.slice(0, -1) : inner;
  const cells: string[] = [];
  let cur = '';
  let inCode = false;
  for (let idx = 0; idx < trimmed.length; idx++) {
    const ch = trimmed[idx];
    if (ch === '\\' && trimmed[idx + 1] === '|') {
      cur += '|';
      idx++;
      continue;
    }
    if (ch === '`' && codeAware) {
      inCode = !inCode;
      cur += ch;
      continue;
    }
    if (ch === '|' && !inCode) {
      cells.push(cur.trim());
      cur = '';
      continue;
    }
    cur += ch;
  }
  // An unbalanced backtick would swallow every later pipe in the row into one cell: fall back to plain splitting.
  if (inCode) return splitTableRow(line, false);
  cells.push(cur.trim());
  return cells;
}

function parseSeparatorRow(line: string): Array<'left' | 'center' | 'right'> | null {
  if (!line.includes('|')) return null;
  const cells = splitTableRow(line);
  if (cells.length === 0 || !cells.every((c) => TABLE_SEP_CELL.test(c))) return null;
  return cells.map((c) => {
    const left = c.startsWith(':');
    const right = c.endsWith(':');
    if (left && right) return 'center';
    if (right) return 'right';
    return 'left';
  });
}

function isTableStart(lines: string[], idx: number): boolean {
  if (idx + 1 >= lines.length) return false;
  if (!lines[idx].includes('|')) return false;
  const sep = parseSeparatorRow(lines[idx + 1]);
  // GFM: the header and the delimiter row must have the same number of cells, otherwise it is just text.
  return sep !== null && splitTableRow(lines[idx]).length === sep.length;
}

function highlightCode(code: string, lang: string): React.ReactNode[] {
  const isMarkup = ['json', 'yaml', 'yml', 'toml', 'md'].includes(lang.toLowerCase());
  const pattern = isMarkup
    ? /("(?:\\.|[^"\\])*")|(\b(?:true|false|null)\b)|(#.*$)|(-?\b\d+(?:\.\d+)?\b)/gm
    : /(\/\/.*$|#.*$)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)|(\b(?:import|export|from|const|let|var|function|return|async|await|if|else|for|while|class|def|try|except|catch|finally|type|interface|extends|implements|true|false|null|None|True|False|new|in|of|as|throw|raise|with|pass|lambda|and|or|not)\b)|(\b\d+(?:\.\d+)?\b)/gm;

  const nodes: React.ReactNode[] = [];
  let last = 0;
  let match: RegExpExecArray | null;
  let idx = 0;
  while ((match = pattern.exec(code)) !== null) {
    if (match.index > last) {
      nodes.push(<Fragment key={`t-${idx++}`}>{code.slice(last, match.index)}</Fragment>);
    }
    const text = match[0];
    let cls = 'text-zinc-200';
    if (isMarkup) {
      if (match[1]) cls = 'text-emerald-300/90';
      else if (match[2]) cls = 'text-sky-300';
      else if (match[3]) cls = 'text-zinc-400 italic';
      else if (match[4]) cls = 'text-amber-300';
    } else {
      if (match[1]) cls = 'text-zinc-400 italic';
      else if (match[2]) cls = 'text-emerald-300/90';
      else if (match[3]) cls = 'text-sky-300';
      else if (match[4]) cls = 'text-amber-300';
    }
    nodes.push(
      <span key={`h-${idx++}`} className={cls}>
        {text}
      </span>
    );
    last = pattern.lastIndex;
  }
  if (last < code.length) nodes.push(<Fragment key={`e-${idx}`}>{code.slice(last)}</Fragment>);
  return nodes;
}

function CodeBlock({ code, lang }: { code: string; lang: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // ignore clipboard denial
    }
  };
  return (
    <div className="my-3 overflow-hidden rounded-lg border border-nx-line2 bg-nx-panel">
      <div className="flex items-center justify-between border-b border-nx-line bg-nx-raised px-3 py-1.5">
        <span className="font-mono text-[11px] text-zinc-400">{lang || 'text'}</span>
        <button
          type="button"
          onClick={() => void copy()}
          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-mono text-[11px] text-zinc-400 transition-colors hover:bg-white/5 hover:text-zinc-100"
        >
          {copied ? <Check className="h-3 w-3 text-emerald-400" /> : <Copy className="h-3 w-3" />}
          {copied ? 'Copied' : 'Copy'}
        </button>
      </div>
      <pre className="overflow-x-auto p-3.5 font-mono text-[12.5px] leading-relaxed text-zinc-200">
        <code>{highlightCode(code, lang)}</code>
      </pre>
    </div>
  );
}

function renderInline(text: string): React.ReactNode[] {
  const parts: React.ReactNode[] = [];
  // _emphasis_ only counts at word edges, so snake_case identifiers (fresh_chat_per_topic) are left intact.
  const re = /(`[^`]+`|\*\*[^*]+\*\*|(?<![A-Za-z0-9_])_[^_\s](?:[^_]*[^_\s])?_(?![A-Za-z0-9_])|\[[^\]]+\]\([^)]+\))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let key = 0;
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push(<Fragment key={`i-${key++}`}>{text.slice(last, m.index)}</Fragment>);
    const tok = m[0];
    if (tok.startsWith('`')) {
      parts.push(
        <code key={`c-${key++}`} className="rounded bg-white/[0.06] px-1.5 py-0.5 font-mono text-[12.5px] text-zinc-100">
          {tok.slice(1, -1)}
        </code>
      );
    } else if (tok.startsWith('**')) {
      parts.push(
        <strong key={`b-${key++}`} className="font-semibold text-zinc-100">
          {renderInline(tok.slice(2, -2))}
        </strong>
      );
    } else if (tok.startsWith('_')) {
      parts.push(
        <em key={`em-${key++}`} className="italic text-zinc-300">
          {tok.slice(1, -1)}
        </em>
      );
    } else if (tok.startsWith('[')) {
      const lm = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(tok);
      if (lm && SAFE_URL.test(lm[2])) {
        parts.push(
          <a key={`a-${key++}`} href={lm[2]} target="_blank" rel="noopener noreferrer" className="text-sky-400 underline decoration-sky-400/40 underline-offset-2 hover:text-sky-300">
            {lm[1]}
          </a>
        );
      } else {
        parts.push(<Fragment key={`l-${key++}`}>{tok}</Fragment>);
      }
    }
    last = re.lastIndex;
  }
  if (last < text.length) parts.push(<Fragment key={`t-${key}`}>{text.slice(last)}</Fragment>);
  return parts;
}

/** Fast, zero-dependency, XSS-safe Markdown renderer with syntax-highlighted code blocks. */
export const MarkdownView = memo(function MarkdownView({ content }: { content: string }) {
  const blocks: React.ReactNode[] = [];
  const lines = content.replace(/\r\n/g, '\n').split('\n');
  let i = 0;
  let k = 0;

  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith('```')) {
      const lang = line.slice(3).trim();
      const buf: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith('```')) {
        buf.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      blocks.push(<CodeBlock key={`cb-${k++}`} code={buf.join('\n')} lang={lang} />);
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const hm = /^(#{1,4})\s+(.*)$/.exec(line);
    if (hm) {
      const level = hm[1].length;
      const cls =
        level === 1
          ? 'mt-4 mb-2 text-lg font-semibold text-zinc-100'
          : level === 2
          ? 'mt-4 mb-1.5 text-base font-semibold text-zinc-100'
          : 'mt-3 mb-1 text-sm font-semibold text-zinc-200';
      blocks.push(
        <div key={`h-${k++}`} className={cls}>
          {renderInline(hm[2])}
        </div>
      );
      i++;
      continue;
    }
    if (line.startsWith('> ')) {
      const qLines: string[] = [];
      while (i < lines.length && lines[i].startsWith('> ')) {
        qLines.push(lines[i].slice(2));
        i++;
      }
      blocks.push(
        <blockquote key={`q-${k++}`} className="my-2 border-l-2 border-nx-line3 pl-3.5 text-[13.5px] leading-relaxed text-zinc-400">
          {renderInline(qLines.join(' '))}
        </blockquote>
      );
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ''));
        i++;
      }
      blocks.push(
        <ul key={`ul-${k++}`} className="my-2 list-disc space-y-1 pl-5 text-[14px] leading-relaxed text-zinc-200 marker:text-zinc-400">
          {items.map((it, idx) => (
            <li key={idx}>{renderInline(it)}</li>
          ))}
        </ul>
      );
      continue;
    }
    if (/^\s*\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+\.\s+/, ''));
        i++;
      }
      blocks.push(
        <ol key={`ol-${k++}`} className="my-2 list-decimal space-y-1 pl-5 text-[14px] leading-relaxed text-zinc-200 marker:text-zinc-400">
          {items.map((it, idx) => (
            <li key={idx}>{renderInline(it)}</li>
          ))}
        </ol>
      );
      continue;
    }
    if (isTableStart(lines, i)) {
      const headers = splitTableRow(lines[i]);
      const alignments = parseSeparatorRow(lines[i + 1]) ?? [];
      i += 2;
      const bodyRows: string[][] = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        lines[i].includes('|') &&
        !lines[i].startsWith('```') &&
        !lines[i].startsWith('>') &&
        !/^#{1,4}\s+/.test(lines[i])
      ) {
        bodyRows.push(splitTableRow(lines[i]));
        i++;
      }
      const colCount = Math.max(headers.length, alignments.length, ...bodyRows.map((r) => r.length));
      blocks.push(
        <div key={`tbl-${k++}`} className="my-3 overflow-x-auto rounded-lg border border-nx-line2 bg-nx-panel">
          <table className="w-full border-collapse text-left text-[13px] leading-relaxed">
            <thead className="border-b border-nx-line2 bg-nx-raised">
              <tr>
                {Array.from({ length: colCount }, (_, ci) => (
                  <th
                    key={ci}
                    scope="col"
                    style={{ textAlign: alignments[ci] ?? 'left' }}
                    className="px-3 py-2 font-semibold text-zinc-100"
                  >
                    {renderInline(headers[ci] ?? '')}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-nx-line">
              {bodyRows.map((row, ri) => (
                <tr key={ri} className="hover:bg-white/[0.02]">
                  {Array.from({ length: colCount }, (_, ci) => (
                    <td
                      key={ci}
                      style={{ textAlign: alignments[ci] ?? 'left' }}
                      className="px-3 py-2 align-top text-zinc-300"
                    >
                      {renderInline(row[ci] ?? '')}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }
    const pLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].startsWith('```') &&
      !lines[i].startsWith('>') &&
      !/^#{1,4}\s+/.test(lines[i]) &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+\.\s+/.test(lines[i]) &&
      !isTableStart(lines, i)
    ) {
      pLines.push(lines[i]);
      i++;
    }
    blocks.push(
      <p key={`p-${k++}`} className="my-2 text-[14px] leading-[1.65] text-zinc-200">
        {renderInline(pLines.join(' '))}
      </p>
    );
  }

  return <div className="nexus-markdown min-w-0 break-words">{blocks}</div>;
});
