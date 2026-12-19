import { useEffect, useState } from 'react';
import { AlertOctagon, Box, ChevronsUpDown, Command as CommandIcon, FolderGit2, Minus, Pause, Play, RefreshCw, Square, X } from 'lucide-react';
import type { StreamMode } from '../hooks/useEventStream';
import type { ExecutionMode } from '../providers';
import type { NexusStatus } from '../types';

interface Props {
  status: NexusStatus | null;
  backendOk: boolean;
  stream: StreamMode;
  mode: ExecutionMode;
  projectLabel: string;
  projectCount: number;
  viewport: '3d' | '2d';
  onViewport: (v: '3d' | '2d') => void;
  onPalette: () => void;
  onProjectPill: () => void;
  onRefresh: () => void;
  onControl: (action: 'pause' | 'resume' | 'stop') => void;
}

const MODE_LABEL: Record<ExecutionMode, string> = {
  '3-Way Split': '3-WAY ORCHESTRATION',
  Failover: 'FAILOVER',
  Single: 'SINGLE',
  Halted: 'HALTED',
};

const MODE_CLS: Record<ExecutionMode, string> = {
  '3-Way Split': 'border-zinc-400/40 bg-white/5 text-zinc-100',
  Failover: 'border-amber-500/40 bg-amber-500/10 text-amber-300',
  Single: 'border-claude/40 bg-claude/10 text-claude',
  Halted: 'border-red-500/40 bg-red-500/10 text-red-300',
};

export function isTauri(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
}

/** Native window controls; only mounted inside the Tauri shell and loaded lazily so browsers never ship them. */
function WindowControls() {
  const [maximized, setMaximized] = useState(false);
  const act = async (what: 'minimize' | 'toggleMaximize' | 'close') => {
    const { getCurrentWindow } = await import('@tauri-apps/api/window');
    const win = getCurrentWindow();
    if (what === 'minimize') await win.minimize();
    else if (what === 'toggleMaximize') {
      await win.toggleMaximize();
      setMaximized(await win.isMaximized());
    } else await win.close();
  };
  const b = 'flex h-10 w-11 items-center justify-center text-zinc-400 hover:bg-white/10 hover:text-white';
  return (
    <div className="-mr-3 ml-2 flex">
      <button type="button" aria-label="Minimize window" className={b} onClick={() => void act('minimize')}><Minus className="h-3.5 w-3.5" /></button>
      <button type="button" aria-label={maximized ? 'Restore window' : 'Maximize window'} className={b} onClick={() => void act('toggleMaximize')}><Square className="h-3 w-3" /></button>
      <button type="button" aria-label="Close window" className={`${b} hover:!bg-red-600`} onClick={() => void act('close')}><X className="h-3.5 w-3.5" /></button>
    </div>
  );
}

/** Tri-core emblem: amber / cyan / emerald nodes around a steel hub. */
function Emblem() {
  return (
    <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden className="shrink-0">
      <circle cx="11" cy="11" r="9.5" fill="none" stroke="rgba(255,255,255,0.14)" />
      <path d="M11 11 L4.6 6 M11 11 L17.4 6 M11 11 L11 18.5" stroke="rgba(255,255,255,0.28)" />
      <circle cx="4.6" cy="6" r="2.4" fill="#E08A5E" />
      <circle cx="17.4" cy="6" r="2.4" fill="#34D399" />
      <circle cx="11" cy="18.2" r="2.4" fill="#38BDF8" />
      <circle cx="11" cy="11" r="2.1" fill="#CBD5E1" />
    </svg>
  );
}

export function HudBar({ status, backendOk, stream, mode, projectLabel, projectCount, viewport, onViewport, onPalette, onProjectPill, onRefresh, onControl }: Props) {
  const [tauri, setTauri] = useState(false);
  useEffect(() => setTauri(isTauri()), []);

  const live = backendOk && (stream === 'sse' || stream === 'polling');
  const dot = !backendOk ? 'bg-red-500' : live ? 'bg-codex' : 'bg-amber-400';
  const label = !backendOk ? 'OFFLINE' : live ? 'ONLINE' : 'CONNECTING';
  const btn = 'flex items-center gap-1 border px-2 py-1 font-mono text-[11px]';

  return (
    <header
      data-tauri-drag-region
      className="hud-glass z-30 grid h-10 shrink-0 select-none grid-cols-[1fr_auto_1fr] items-center gap-3 border-x-0 border-t-0 px-3"
    >
      <div data-tauri-drag-region className="flex min-w-0 items-center gap-3 font-mono text-[11px]">
        <span className="flex items-center gap-2">
          <Emblem />
          <span className="font-bold tracking-[0.2em] text-zinc-100">NEXUS</span>
          <span className="hidden whitespace-nowrap tracking-[0.14em] text-zinc-500 min-[1500px]:inline">// INDUSTRIAL COMMAND MATRIX</span>
        </span>
        <span data-testid="connection" className="flex items-center gap-1.5 text-zinc-300">
          <span className={`relative inline-flex h-2 w-2 rounded-full ${dot}`}>
            {live && <span className="absolute inset-0 animate-ping rounded-full bg-codex/60 motion-reduce:animate-none" />}
          </span>
          {label}
        </span>
        <button
          type="button"
          onClick={onProjectPill}
          aria-label="Switch active project"
          data-testid="project-pill"
          className="flex min-w-0 max-w-[260px] items-center gap-1.5 border border-surface-border bg-surface-2 px-2 py-0.5 text-zinc-200 hover:text-white"
        >
          <FolderGit2 className="h-3 w-3 shrink-0 text-zinc-400" />
          <span className="truncate">{projectLabel}</span>
          <span className="shrink-0 tabular-nums text-zinc-500">/ {projectCount}</span>
          <ChevronsUpDown className="h-3 w-3 shrink-0 text-zinc-500" />
        </button>
        <span data-testid="exec-mode" className={`hidden border px-2 py-0.5 font-semibold lg:inline ${MODE_CLS[mode]}`}>
          {MODE_LABEL[mode]}
        </span>
        <span
          className={`hidden truncate border px-2 py-0.5 font-semibold min-[1360px]:inline ${
            status?.dispatch_ready ? 'border-codex/40 bg-codex/10 text-codex' : 'border-amber-500/40 bg-amber-500/10 text-amber-400'
          }`}
        >
          {status?.dispatch_ready ? 'DISPATCH READY' : `FAIL-CLOSED: ${status?.dispatch_reason ?? 'LOADING'}`}
        </span>
      </div>

      <button
        type="button"
        onClick={onPalette}
        aria-label="Open command palette"
        className={`${btn} min-w-[190px] justify-between border-surface-border bg-surface-0/70 text-zinc-400 hover:text-white`}
      >
        <span className="flex items-center gap-1.5"><CommandIcon className="h-3 w-3" /> Command Palette</span>
        <kbd className="border border-surface-border px-1 text-[9px] text-zinc-500">Ctrl+K</kbd>
      </button>

      <div data-tauri-drag-region className="flex items-center justify-end gap-1.5">
        <button
          type="button"
          onClick={() => onViewport(viewport === '3d' ? '2d' : '3d')}
          aria-label={viewport === '3d' ? 'Switch to 2D viewport' : 'Switch to 3D viewport'}
          className={`${btn} border-surface-border bg-surface-2 text-zinc-300 hover:text-white`}
        >
          <Box className="h-3 w-3" /> {viewport === '3d' ? '3D' : '2D'}
        </button>
        <button type="button" onClick={onRefresh} aria-label="Refresh" className={`${btn} border-surface-border bg-surface-2 text-zinc-300 hover:text-white`}>
          <RefreshCw className="h-3 w-3" />
        </button>
        <button type="button" onClick={() => onControl('pause')} aria-label="Pause all" className={`${btn} border-amber-500/40 bg-amber-500/10 text-amber-300 hover:bg-amber-500/20`}>
          <Pause className="h-3 w-3" /> <span className="hidden min-[1500px]:inline">PAUSE</span>
        </button>
        <button type="button" onClick={() => onControl('resume')} aria-label="Resume all" className={`${btn} border-codex/40 bg-codex/10 text-codex hover:bg-codex/20`}>
          <Play className="h-3 w-3" /> <span className="hidden min-[1500px]:inline">RESUME</span>
        </button>
        <button type="button" onClick={() => onControl('stop')} aria-label="Emergency stop" className={`${btn} border-red-500/50 bg-red-500/10 font-semibold text-red-400 hover:bg-red-500/20`}>
          <AlertOctagon className="h-3 w-3" /> E-STOP
        </button>
        {tauri && <WindowControls />}
      </div>
    </header>
  );
}
