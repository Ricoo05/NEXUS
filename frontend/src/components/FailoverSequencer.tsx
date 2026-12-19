import { useEffect, useState } from 'react';
import { Reorder } from 'motion/react';
import { ChevronDown, ChevronUp, ChevronsUp, GripVertical } from 'lucide-react';
import { providerHex, isEligible } from '../providers';
import { QuotaMeter } from './QuotaMeter';
import type { AuthCheckReport, NexusSettings, ProviderId, ProviderStatus } from '../types';

interface Props {
  order: ProviderId[];
  providers: ProviderStatus[];
  authReports: Record<string, AuthCheckReport>;
  settings: NexusSettings | null;
  /** Persist a new order (drag drop or buttons). */
  onReorder: (next: ProviderId[]) => void;
  overridden: boolean;
}

const spring = { type: 'spring', stiffness: 520, damping: 40 } as const;

function Pill({ ok, children }: { ok: boolean | null; children: React.ReactNode }) {
  const cls = ok === null ? 'border-surface-border text-zinc-500' : ok ? 'border-codex/40 bg-codex/10 text-codex' : 'border-red-500/40 bg-red-500/10 text-red-300';
  return <span className={`border px-1 font-mono text-[9px] ${cls}`}>{children}</span>;
}

export function failoverStatus(settings: NexusSettings | null, providers: ProviderStatus[]): { label: string; tone: string } {
  const eligible = providers.filter(isEligible).length;
  if (!settings) return { label: 'UNKNOWN', tone: 'text-zinc-500' };
  if (settings.emergency_stop || settings.pause_all) return { label: 'HALTED', tone: 'text-red-300' };
  if (settings.auto_failover === false) return { label: 'MANUAL', tone: 'text-amber-300' };
  if (eligible < 2) return { label: 'NO TARGET', tone: 'text-amber-300' };
  return { label: 'ARMED', tone: 'text-codex' };
}

export function FailoverSequencer({ order, providers, authReports, settings, onReorder, overridden }: Props) {
  const [local, setLocal] = useState<ProviderId[]>(order);
  useEffect(() => setLocal(order), [order]);
  const btn = 'border border-surface-border bg-surface-2 p-0.5 text-zinc-400 hover:text-white disabled:opacity-30 disabled:hover:text-zinc-400';
  const move = (from: number, to: number) => {
    const next = [...local];
    const [item] = next.splice(from, 1);
    next.splice(to, 0, item);
    setLocal(next);
    onReorder(next);
  };
  const warn = settings?.quota_warning_pct ?? 20;
  const crit = settings?.quota_critical_pct ?? 10;
  const fo = failoverStatus(settings, providers);

  return (
    <section aria-label="Failover chain sequencer" className="flex min-h-0 flex-1 flex-col">
      <div className="px-3 pb-2 pt-3">
        <h2 className="font-mono text-[10px] font-semibold uppercase tracking-[0.18em] text-zinc-400">Failover Chain Sequencer</h2>
        <p className="mt-0.5 font-mono text-[9px] text-zinc-600">Drag to reorder, or promote / demote. 01 takes work first.</p>
      </div>
      <Reorder.Group axis="y" values={local} onReorder={setLocal} className="min-h-0 flex-1 space-y-2 overflow-y-auto px-3 pb-2">
        {local.map((id, i) => {
          const p = providers.find((x) => x.id === id);
          const r = authReports[id];
          const hex = providerHex(id);
          const state = p?.paused ? 'paused' : p?.state ?? 'unknown';
          return (
            <Reorder.Item
              key={id}
              value={id}
              transition={spring}
              onDragEnd={() => onReorder(local)}
              data-testid={`seq-${id}`}
              className="relative cursor-grab border border-surface-border bg-surface-0/80 px-2.5 py-2 active:cursor-grabbing"
              style={{ borderLeft: `2px solid ${hex}` }}
            >
              <div className="flex items-center gap-1.5">
                <GripVertical className="h-3 w-3 text-zinc-600" aria-hidden />
                <span className="font-mono text-[11px] font-bold tracking-wider" style={{ color: hex }}>
                  {String(i + 1).padStart(2, '0')} | {id.toUpperCase()}
                </span>
                <span className="ml-auto font-mono text-[9px] uppercase text-zinc-400">{state}</span>
              </div>
              <div className="mt-1.5 flex flex-wrap gap-1">
                <Pill ok={r ? r.authentication === 'signed_in' : p?.authentication === 'signed_in' ? true : null}>
                  {r ? r.authentication : p?.authentication === 'signed_in' ? 'signed_in' : 'auth: unverified'}
                </Pill>
                <Pill ok={r?.appcontainer_sid && !r.error ? true : null}>{r?.appcontainer_sid && !r.error ? 'AppContainer' : 'AppContainer: unverified'}</Pill>
              </div>
              <div className="mt-1.5">
                <QuotaMeter pct={p?.quota_remaining_pct} warnPct={warn} critPct={crit} color={hex} source={p?.source} confidence={p?.confidence} />
              </div>
              <div className="mt-1.5 flex gap-1">
                <button type="button" aria-label={`Promote ${id} to primary`} disabled={i === 0} onClick={() => move(i, 0)} className={btn}><ChevronsUp className="h-3 w-3" /></button>
                <button type="button" aria-label={`Move ${id} earlier`} disabled={i === 0} onClick={() => move(i, i - 1)} className={btn}><ChevronUp className="h-3 w-3" /></button>
                <button type="button" aria-label={`Move ${id} later`} disabled={i === local.length - 1} onClick={() => move(i, i + 1)} className={btn}><ChevronDown className="h-3 w-3" /></button>
              </div>
            </Reorder.Item>
          );
        })}
      </Reorder.Group>
      {overridden && (
        <p className="px-3 pb-2 font-mono text-[9px] text-amber-300">
          Running backend is overridden by NEXUS_PROVIDER_ORDER / --provider-order; the saved order applies once removed.
        </p>
      )}
      <footer className="border-t border-surface-border px-3 py-2 font-mono text-[10px] tabular-nums">
        <div className="flex justify-between text-zinc-400">
          <span>{warn}% / {crit}% PROACTIVE THRESHOLDS</span>
        </div>
        <div className="mt-0.5 flex justify-between">
          <span className="text-zinc-500">FAILOVER:</span>
          <span data-testid="failover-status" className={fo.tone}>{fo.label}</span>
        </div>
        <div className="mt-0.5 text-[9px] leading-tight text-zinc-600">Thresholds act only when a provider reports real quota numbers.</div>
      </footer>
    </section>
  );
}
