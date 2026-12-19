import { useEffect, useRef } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { Command } from 'cmdk';
import {
  ArrowUpToLine,
  Box,
  FileCheck2,
  FlaskConical,
  FolderGit2,
  Maximize2,
  RefreshCw,
  Route,
  Send,
  ShieldCheck,
  TerminalSquare,
} from 'lucide-react';
import { PROVIDER_IDS } from '../providers';
import type { ProviderId } from '../types';

export interface PaletteActions {
  dispatchNewTask: () => void;
  runHealthCheck: () => void;
  simulateFailover: () => void;
  toggleConsole: () => void;
  setRouting: (mode: string) => void;
  promoteNextProvider: () => void;
  fitGraph: () => void;
  rescanProjects: () => void;
  syncContext: () => void;
  toggleViewport: () => void;
  viewport: '3d' | '2d';
  /** Switch Active Project: searchable across every indexed Codex / local project. */
  projects: Array<{ id: string; label: string; origin: string }>;
  switchProject: (id: string) => void;
  goTo: Array<{ id: string; label: string; run: () => void }>;
}

interface Props {
  open: boolean;
  onClose: () => void;
  actions: PaletteActions;
}

const item =
  'flex cursor-pointer items-center gap-2.5 rounded-sm px-2.5 py-2 text-xs text-zinc-300 aria-selected:bg-surface-2 aria-selected:text-white';

export function CommandPalette({ open, onClose, actions }: Props) {
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (open) window.setTimeout(() => input.current?.focus(), 0);
  }, [open]);

  const run = (fn: () => void) => () => {
    onClose();
    fn();
  };

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          key="palette"
          className="fixed inset-0 z-50 flex items-start justify-center bg-black/55 px-4 pt-[14vh] backdrop-blur-[2px]"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          onMouseDown={(e) => {
            if (e.target === e.currentTarget) onClose();
          }}
        >
          <motion.div
            role="dialog"
            aria-modal="true"
            aria-label="Command palette"
            initial={{ y: -12, scale: 0.98, opacity: 0 }}
            animate={{ y: 0, scale: 1, opacity: 1 }}
            exit={{ y: -8, scale: 0.98, opacity: 0 }}
            transition={{ type: 'spring', stiffness: 520, damping: 38 }}
            className="hud-glass w-full max-w-xl overflow-hidden rounded-sm shadow-2xl"
          >
            <Command
              label="NEXUS command palette"
              loop
              onKeyDown={(e) => {
                if (e.key === 'Escape') onClose();
              }}
            >
              <Command.Input
                ref={input}
                placeholder="Type a command…"
                className="w-full border-b border-surface-border bg-transparent px-4 py-3 font-mono text-sm text-zinc-100 placeholder:text-zinc-600 focus:outline-none"
              />
              <Command.List className="max-h-[52vh] overflow-y-auto p-1.5">
                <Command.Empty className="px-3 py-6 text-center font-mono text-xs text-zinc-500">No matching command.</Command.Empty>
                <Command.Group heading="Actions" className="px-1 text-[10px] uppercase tracking-widest text-zinc-600 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1">
                  <Command.Item className={item} onSelect={run(actions.rescanProjects)}>
                    <RefreshCw className="h-3.5 w-3.5" /> Rescan Codex Projects
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.syncContext)}>
                    <FileCheck2 className="h-3.5 w-3.5" /> Sync Shared Context (AGENTS.md)
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.toggleViewport)}>
                    <Box className="h-3.5 w-3.5" /> Toggle 3D / 2D Mode ({actions.viewport.toUpperCase()})
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.dispatchNewTask)}>
                    <Send className="h-3.5 w-3.5" /> Dispatch New Task
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.runHealthCheck)}>
                    <ShieldCheck className="h-3.5 w-3.5" /> Run Zero-Token Health Check (--check all 3)
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.simulateFailover)}>
                    <FlaskConical className="h-3.5 w-3.5" /> Simulate Dry-Run Failover
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.toggleConsole)}>
                    <TerminalSquare className="h-3.5 w-3.5" /> Toggle Log Console
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.promoteNextProvider)}>
                    <ArrowUpToLine className="h-3.5 w-3.5" /> Promote Next Failover Provider
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(actions.fitGraph)}>
                    <Maximize2 className="h-3.5 w-3.5" /> Fit Graph View
                  </Command.Item>
                </Command.Group>
                <Command.Group heading="Switch Active Project" className="px-1 text-[10px] uppercase tracking-widest text-zinc-600 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1">
                  {actions.projects.map((pr) => (
                    <Command.Item key={pr.id} className={item} value={`project ${pr.label} ${pr.origin} ${pr.id}`} onSelect={run(() => actions.switchProject(pr.id))}>
                      <FolderGit2 className="h-3.5 w-3.5" /> {pr.label}
                      <span className="ml-auto font-mono text-[9px] text-zinc-600">{pr.origin.toUpperCase()}</span>
                    </Command.Item>
                  ))}
                </Command.Group>
                <Command.Group heading="Switch Routing Mode" className="px-1 text-[10px] uppercase tracking-widest text-zinc-600 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1">
                  <Command.Item className={item} onSelect={run(() => actions.setRouting('autonomous'))}>
                    <Route className="h-3.5 w-3.5" /> Routing: Auto 3-Way
                  </Command.Item>
                  <Command.Item className={item} onSelect={run(() => actions.setRouting('failover_chain'))}>
                    <Route className="h-3.5 w-3.5" /> Routing: Failover Chain
                  </Command.Item>
                  {PROVIDER_IDS.map((p: ProviderId) => (
                    <Command.Item key={p} className={item} onSelect={run(() => actions.setRouting(`${p}_priority`))}>
                      <Route className="h-3.5 w-3.5" /> Routing: Target {p[0].toUpperCase() + p.slice(1)}
                    </Command.Item>
                  ))}
                </Command.Group>
                <Command.Group heading="Go to" className="px-1 text-[10px] uppercase tracking-widest text-zinc-600 [&_[cmdk-group-heading]]:px-2.5 [&_[cmdk-group-heading]]:py-1">
                  {actions.goTo.map((g) => (
                    <Command.Item key={g.id} className={item} value={`go to ${g.label}`} onSelect={run(g.run)}>
                      {g.label}
                    </Command.Item>
                  ))}
                </Command.Group>
              </Command.List>
              <div className="flex items-center justify-between border-t border-surface-border px-3 py-1.5 font-mono text-[10px] text-zinc-600">
                <span>↑↓ navigate · ↵ run · esc close</span>
                <span>Ctrl+K</span>
              </div>
            </Command>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
