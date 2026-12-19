import { useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import { ChevronUp, Copy, Pause, Play, Search, TerminalSquare } from 'lucide-react';
import { providerHex } from '../providers';
import type { StreamMode } from '../hooks/useEventStream';
import type { NexusEvent } from '../types';

type Chip = 'all' | 'coordinator' | 'claude' | 'antigravity' | 'codex';
const CHIPS: Chip[] = ['all', 'coordinator', 'claude', 'antigravity', 'codex'];

interface Props {
  events: NexusEvent[];
  mode: StreamMode;
  open: boolean;
  onToggle: () => void;
}

const MODE_LABEL: Record<StreamMode, { text: string; cls: string }> = {
  sse: { text: 'SSE', cls: 'border-codex/40 bg-codex/10 text-codex' },
  polling: { text: 'POLLING', cls: 'border-amber-500/40 bg-amber-500/10 text-amber-300' },
  connecting: { text: 'CONNECTING', cls: 'border-surface-border bg-surface-2 text-zinc-400' },
  offline: { text: 'OFFLINE', cls: 'border-red-500/40 bg-red-500/10 text-red-300' },
};

const SEVERITY: Record<string, string> = { error: 'text-red-400', warning: 'text-amber-300', info: 'text-zinc-300' };

function clock(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toISOString().slice(11, 23);
}

export function formatLogLine(e: NexusEvent): string {
  const who = (e.provider ?? 'coordinator').toUpperCase();
  return `${clock(e.ts)} [${who}] ${e.event_type}${e.task_id ? ` ${e.task_id}` : ''}: ${e.message}`;
}

/** Docked, collapsible multiplexed console. Height animates with a spring. */
export function LogDrawer({ events, mode, open, onToggle }: Props) {
  const [chip, setChip] = useState<Chip>('all');
  const [query, setQuery] = useState('');
  const [follow, setFollow] = useState(true);
  const [copied, setCopied] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return events.filter((e) => {
      if (chip === 'coordinator' && e.provider) return false;
      if (chip !== 'all' && chip !== 'coordinator' && e.provider !== chip) return false;
      return !q || formatLogLine(e).toLowerCase().includes(q);
    });
  }, [events, chip, query]);

  useEffect(() => {
    if (open && follow && scroller.current) scroller.current.scrollTop = scroller.current.scrollHeight;
  }, [visible, open, follow]);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(visible.map(formatLogLine).join('\n'));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      setCopied(false);
    }
  };

  const m = MODE_LABEL[mode];
  const iconBtn = 'inline-flex items-center gap-1 rounded-sm border border-surface-border bg-surface-2 px-2 py-0.5 font-mono text-[10px] uppercase text-zinc-300 hover:text-white';
  return (
    <motion.section
      aria-label="Log console"
      initial={false}
      animate={{ height: open ? 260 : 34 }}
      transition={{ type: 'spring', stiffness: 380, damping: 38 }}
      className="hud-glass relative z-10 flex shrink-0 flex-col overflow-hidden border-x-0 border-b-0"
    >
      <div className="flex h-[34px] shrink-0 items-center gap-2 border-b border-surface-border px-3">
        <button type="button" onClick={onToggle} aria-expanded={open} aria-label="Toggle log console" className="flex items-center gap-1.5 font-mono text-[11px] uppercase tracking-wider text-zinc-300 hover:text-white">
          <TerminalSquare className="h-3.5 w-3.5" /> Console
          <motion.span animate={{ rotate: open ? 180 : 0 }} className="inline-flex"><ChevronUp className="h-3 w-3" /></motion.span>
        </button>
        <span data-testid="stream-mode" className={`rounded-sm border px-1.5 py-0.5 font-mono text-[10px] ${m.cls}`}>STREAM: {m.text}</span>
        <span className="font-mono text-[10px] tabular-nums text-zinc-500">{visible.length}/{events.length}</span>
        {open && (
          <div className="ml-2 flex items-center gap-1">
            {CHIPS.map((c) => (
              <button
                key={c}
                type="button"
                onClick={() => setChip(c)}
                aria-pressed={chip === c}
                className={`rounded-sm border px-1.5 py-0.5 font-mono text-[10px] uppercase ${
                  chip === c ? 'border-zinc-400 bg-surface-2 text-zinc-100' : 'border-surface-border text-zinc-500 hover:text-zinc-300'
                }`}
                style={chip === c && c !== 'all' && c !== 'coordinator' ? { color: providerHex(c), borderColor: providerHex(c) } : undefined}
              >
                {c}
              </button>
            ))}
          </div>
        )}
        {open && (
          <div className="ml-auto flex items-center gap-1.5">
            <label className="flex items-center gap-1 rounded-sm border border-surface-border bg-surface-0 px-1.5 py-0.5">
              <Search className="h-3 w-3 text-zinc-500" />
              <input
                aria-label="Search logs"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="search"
                className="w-32 bg-transparent font-mono text-[11px] text-zinc-200 placeholder:text-zinc-600 focus:outline-none"
              />
            </label>
            <button type="button" onClick={() => setFollow((f) => !f)} aria-pressed={follow} className={iconBtn}>
              {follow ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />} {follow ? 'Auto-scroll' : 'Paused'}
            </button>
            <button type="button" onClick={() => void copy()} className={iconBtn}>
              <Copy className="h-3 w-3" /> {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
        )}
      </div>
      {open && (
        <div ref={scroller} role="log" aria-live="off" className="min-h-0 flex-1 overflow-y-auto px-3 py-1.5 font-mono text-[11px] leading-5">
          {visible.length === 0 ? (
            <div className="text-zinc-600">No log lines match. Waiting for the coordinator…</div>
          ) : (
            visible.map((e) => (
              <div key={e.id} className="whitespace-pre-wrap break-words">
                <span className="tabular-nums text-zinc-600">{clock(e.ts)}</span>{' '}
                <span className="font-semibold" style={{ color: e.provider ? providerHex(e.provider) : '#A1A1AA' }}>
                  [{(e.provider ?? 'coordinator').toUpperCase()}]
                </span>{' '}
                <span className={SEVERITY[e.severity] ?? 'text-zinc-300'}>
                  {e.event_type}
                  {e.task_id ? ` ${e.task_id}` : ''}: {e.message}
                </span>
              </div>
            ))
          )}
        </div>
      )}
    </motion.section>
  );
}
