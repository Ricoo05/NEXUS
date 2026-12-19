import { forwardRef, useImperativeHandle, useRef } from 'react';
import { motion } from 'motion/react';
import { Send } from 'lucide-react';
import { PROVIDER_IDS, providerHex } from '../providers';
import type { ProviderId } from '../types';

export type RoutingChoice = 'auto' | 'chain' | ProviderId;

/** Map a backend `routing_mode` onto the composer choice it represents (or null for other modes). */
export function choiceForMode(mode: string | undefined): RoutingChoice | null {
  if (!mode) return null;
  if (['autonomous', 'automatic', 'balanced'].includes(mode)) return 'auto';
  if (mode === 'failover_chain') return 'chain';
  const m = mode.replace(/_(priority|only)$/, '');
  return (PROVIDER_IDS as readonly string[]).includes(m) ? (m as ProviderId) : null;
}

export function modeForChoice(choice: RoutingChoice): string {
  if (choice === 'auto') return 'autonomous';
  if (choice === 'chain') return 'failover_chain';
  return `${choice}_priority`;
}

export interface ComposerHandle {
  focus: () => void;
}

export interface ComposerProject {
  id: string;
  label: string;
}

interface Props {
  prompt: string;
  onPrompt: (v: string) => void;
  onDispatch: () => void;
  routingMode: string | undefined;
  onRoutingMode: (mode: string) => void;
  projects: ComposerProject[];
  project: string;
  onProject: (id: string) => void;
  dispatchReady: boolean;
  dispatchReason: string;
}

const CHOICES: Array<{ id: RoutingChoice; label: string }> = [
  { id: 'auto', label: 'Auto 3-Way' },
  { id: 'chain', label: 'Failover Chain' },
  { id: 'claude', label: 'Claude' },
  { id: 'antigravity', label: 'Antigravity' },
  { id: 'codex', label: 'Codex' },
];

/** Persistent floating command composer. Ctrl+Enter plans the prompt into the coordinator ledger. */
export const ComposerDock = forwardRef<ComposerHandle, Props>(function ComposerDock(props, ref) {
  const area = useRef<HTMLTextAreaElement>(null);
  useImperativeHandle(ref, () => ({ focus: () => area.current?.focus() }));
  const active = choiceForMode(props.routingMode);
  const current = props.projects.find((p) => p.id === props.project);

  return (
    <div className="pointer-events-none flex shrink-0 justify-center px-4 pb-2 pt-1">
      <form
        aria-label="Command composer"
        onSubmit={(e) => {
          e.preventDefault();
          props.onDispatch();
        }}
        className="hud-glass pointer-events-auto w-full max-w-4xl p-2.5 shadow-[0_8px_30px_-12px_rgba(0,0,0,0.8)]"
      >
        <div className="flex items-end gap-2">
          <textarea
            ref={area}
            aria-label="Task prompt"
            value={props.prompt}
            onChange={(e) => props.onPrompt(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                props.onDispatch();
              }
            }}
            rows={2}
            placeholder={`Describe the task for ${current?.label ?? '@all-projects'} — NEXUS decomposes it into backend / frontend / review slices…`}
            className="min-h-[44px] flex-1 resize-none border border-surface-border bg-surface-0/80 p-2 font-mono text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-zinc-500 focus:outline-none"
          />
          <button
            type="submit"
            disabled={!props.prompt.trim()}
            className="inline-flex h-[44px] items-center gap-1.5 border border-zinc-500 bg-surface-2 px-3 font-mono text-xs font-semibold text-zinc-100 hover:bg-zinc-800 disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" /> DISPATCH <kbd className="border border-zinc-600 px-1 text-[9px] font-normal text-zinc-400">Ctrl+↵</kbd>
          </button>
        </div>
        <div className="mt-2 flex flex-wrap items-center gap-2 font-mono text-[10px]">
          <label className="flex items-center gap-1 text-zinc-500">
            target
            <select
              aria-label="Target project"
              value={props.project}
              onChange={(e) => props.onProject(e.target.value)}
              className="max-w-[200px] border border-surface-border bg-surface-0 px-1.5 py-1 text-zinc-100"
            >
              {props.projects.map((p) => (
                <option key={p.id} value={p.id}>{p.label}</option>
              ))}
            </select>
          </label>
          <div role="radiogroup" aria-label="Routing mode" className="relative flex border border-surface-border bg-surface-0/70 p-0.5">
            {CHOICES.map((c) => {
              const on = active === c.id;
              return (
                <button
                  key={c.id}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => props.onRoutingMode(modeForChoice(c.id))}
                  className={`relative px-2 py-1 uppercase tracking-wide ${on ? 'text-white' : 'text-zinc-500 hover:text-zinc-300'}`}
                >
                  {on && (
                    <motion.span
                      layoutId="routing-pill"
                      transition={{ type: 'spring', stiffness: 500, damping: 38 }}
                      className="absolute inset-0 bg-surface-2"
                      aria-hidden
                    />
                  )}
                  <span className="relative" style={on && c.id !== 'auto' && c.id !== 'chain' ? { color: providerHex(c.id) } : undefined}>{c.label}</span>
                </button>
              );
            })}
          </div>
          {active === null && props.routingMode && <span className="text-zinc-500">custom mode: {props.routingMode}</span>}
          <span className={`ml-auto ${props.dispatchReady ? 'text-codex' : 'text-amber-400'}`}>
            {props.dispatchReady ? 'dispatch ready' : `plans only · ${props.dispatchReason}`}
          </span>
        </div>
      </form>
    </div>
  );
});
