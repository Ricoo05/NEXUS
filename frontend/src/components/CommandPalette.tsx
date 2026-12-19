import { useEffect, useRef } from 'react';
import { Command } from 'cmdk';
import {
  FileCheck2,
  FolderGit2,
  LogOut,
  MessageSquare,
  PanelRight,
  Plus,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import { EXECUTION_MODES } from '../models';
import type { ExecutionModeV2, ThreadRecord } from '../v2Types';
import type { DrawerTab } from './RightDrawer';

export interface PaletteProps {
  open: boolean;
  onClose: () => void;
  projects: Array<{ id: string; label: string; origin: string }>;
  threads: ThreadRecord[];
  onNewThread: () => void;
  onSelectThread: (id: string) => void;
  onSelectProject: (id: string) => void;
  onSelectMode: (mode: ExecutionModeV2) => void;
  onOpenDrawer: (tab: DrawerTab) => void;
  onRescan: () => void;
  onRunAuthCheck: () => void;
  onOpenSyncModal: () => void;
  onSignOut?: () => void;
}

const ITEM_CLS =
  'flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-[12.5px] text-zinc-300 aria-selected:bg-white/[0.08] aria-selected:text-white';

export function CommandPalette(props: PaletteProps) {
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (props.open) window.setTimeout(() => inputRef.current?.focus(), 0);
  }, [props.open]);

  if (!props.open) return null;

  const run = (fn: () => void) => () => {
    props.onClose();
    fn();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 px-4 pt-[14vh] backdrop-blur-[2px]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) props.onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
        className="w-full max-w-lg overflow-hidden rounded-xl border border-nx-line2 bg-nx-raised shadow-2xl"
      >
        <Command
          label="NEXUS command palette"
          loop
          onKeyDown={(e) => {
            if (e.key === 'Escape') props.onClose();
          }}
        >
          <Command.Input
            ref={inputRef}
            placeholder="Jump to a thread, project, or action…"
            className="w-full border-b border-nx-line2 bg-transparent px-4 py-3 text-[13.5px] text-zinc-100 placeholder:text-zinc-400 focus:outline-none"
          />
          <Command.List className="max-h-[52vh] overflow-y-auto p-1.5">
            <Command.Empty className="px-3 py-6 text-center text-xs text-zinc-400">No results found.</Command.Empty>

            <Command.Group heading="Actions" className="px-1 text-[10px] uppercase tracking-wider text-zinc-400 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1.5">
              <Command.Item className={ITEM_CLS} onSelect={run(props.onNewThread)}>
                <Plus className="h-3.5 w-3.5 text-zinc-400" /> New Thread
              </Command.Item>
              <Command.Item className={ITEM_CLS} onSelect={run(props.onRescan)}>
                <RefreshCw className="h-3.5 w-3.5 text-zinc-400" /> Rescan Projects
              </Command.Item>
              <Command.Item className={ITEM_CLS} onSelect={run(props.onOpenSyncModal)}>
                <FileCheck2 className="h-3.5 w-3.5 text-zinc-400" /> Sync AGENTS.md
              </Command.Item>
              <Command.Item className={ITEM_CLS} onSelect={run(props.onRunAuthCheck)}>
                <ShieldCheck className="h-3.5 w-3.5 text-zinc-400" /> Run Zero-Token Auth Check
              </Command.Item>
              <Command.Item className={ITEM_CLS} onSelect={run(() => props.onOpenDrawer('diffs'))}>
                <PanelRight className="h-3.5 w-3.5 text-zinc-400" /> Open Live Diffs
              </Command.Item>
              <Command.Item className={ITEM_CLS} onSelect={run(() => props.onOpenDrawer('failover'))}>
                <PanelRight className="h-3.5 w-3.5 text-zinc-400" /> Open Failover &amp; Quotas
              </Command.Item>
              <Command.Item className={ITEM_CLS} onSelect={run(() => props.onOpenDrawer('security'))}>
                <PanelRight className="h-3.5 w-3.5 text-zinc-400" /> Open Security &amp; Isolation
              </Command.Item>
              <Command.Item className={ITEM_CLS} onSelect={run(() => props.onOpenDrawer('logs'))}>
                <PanelRight className="h-3.5 w-3.5 text-zinc-400" /> Open Raw Logs
              </Command.Item>
              {props.onSignOut && (
                <Command.Item className={ITEM_CLS} onSelect={run(props.onSignOut)}>
                  <LogOut className="h-3.5 w-3.5 text-zinc-400" /> Sign Out
                </Command.Item>
              )}
            </Command.Group>

            <Command.Group heading="Modes" className="px-1 text-[10px] uppercase tracking-wider text-zinc-400 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1.5">
              {EXECUTION_MODES.map((m) => (
                <Command.Item key={m.id} className={ITEM_CLS} onSelect={run(() => props.onSelectMode(m.id))}>
                  <Sparkles className="h-3.5 w-3.5 text-zinc-400" /> Mode: {m.label}
                </Command.Item>
              ))}
            </Command.Group>

            {props.threads.length > 0 && (
              <Command.Group heading="Threads" className="px-1 text-[10px] uppercase tracking-wider text-zinc-400 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1.5">
                {props.threads.slice(0, 15).map((t) => (
                  <Command.Item
                    key={t.id}
                    value={`thread ${t.title} ${t.projectId}`}
                    className={ITEM_CLS}
                    onSelect={run(() => props.onSelectThread(t.id))}
                  >
                    <MessageSquare className="h-3.5 w-3.5 text-zinc-400" />
                    <span className="truncate">{t.title}</span>
                    <span className="ml-auto font-mono text-[10px] text-zinc-400">{t.projectId}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}

            {props.projects.length > 0 && (
              <Command.Group heading="Projects" className="px-1 text-[10px] uppercase tracking-wider text-zinc-400 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1.5">
                {props.projects.slice(0, 30).map((p) => (
                  <Command.Item
                    key={p.id}
                    value={`project ${p.label} ${p.origin} ${p.id}`}
                    className={ITEM_CLS}
                    onSelect={run(() => props.onSelectProject(p.id))}
                  >
                    <FolderGit2 className="h-3.5 w-3.5 text-zinc-400" />
                    <span className="truncate">{p.label}</span>
                    <span className="ml-auto font-mono text-[10px] text-zinc-400">{p.origin}</span>
                  </Command.Item>
                ))}
              </Command.Group>
            )}
          </Command.List>
          <div className="flex items-center justify-between border-t border-nx-line2 px-3.5 py-2 font-mono text-[10px] text-zinc-400">
            <span>↑↓ navigate · ↵ select · esc close</span>
            <span>Ctrl+K</span>
          </div>
        </Command>
      </div>
    </div>
  );
}
