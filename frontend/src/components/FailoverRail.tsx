import { motion } from 'motion/react';
import { ChevronDown, ChevronUp, ChevronsUp } from 'lucide-react';
import { providerBadge, providerHex } from '../providers';
import type { ProviderId, ProviderStatus } from '../types';

interface Props {
  order: ProviderId[];
  providers: ProviderStatus[];
  onReorder: (next: ProviderId[]) => void;
  overridden?: boolean;
}

const spring = { type: 'spring', stiffness: 520, damping: 40 } as const;

function move(order: ProviderId[], from: number, to: number): ProviderId[] {
  const next = [...order];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}

/** Reorderable failover priority rail. Position 1 is the primary; order is persisted by the backend. */
export function FailoverRail({ order, providers, onReorder, overridden }: Props) {
  const btn = 'rounded-sm border border-surface-border bg-surface-2 p-1 text-zinc-400 hover:text-white disabled:opacity-30 disabled:hover:text-zinc-400';
  return (
    <div className="border border-surface-border bg-surface-1 p-4">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">Failover priority chain</h3>
        <span className="font-mono text-[10px] text-zinc-500">{order.join(' → ')}</span>
      </div>
      <ol aria-label="Failover priority" className="flex flex-col gap-2 md:flex-row md:items-stretch">
        {order.map((id, i) => {
          const p = providers.find((x) => x.id === id);
          const state = p?.paused ? 'paused' : p?.state ?? 'unknown';
          const color = providerHex(id);
          return (
            <motion.li
              key={id}
              layout
              transition={spring}
              data-testid={`rail-${id}`}
              className="relative flex-1 rounded-sm border border-surface-border bg-surface-0 px-3 py-2.5"
            >
              {i === 0 && (
                <motion.span
                  layoutId="primary-ring"
                  transition={spring}
                  aria-hidden
                  className="pointer-events-none absolute -inset-px rounded-sm border"
                  style={{ borderColor: color, boxShadow: `0 0 14px -6px ${color}` }}
                />
              )}
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-[10px] tabular-nums text-zinc-500">#{i + 1}{i === 0 ? ' PRIMARY' : ''}</span>
                <span className={`rounded-sm border px-1.5 py-0.5 font-mono text-[10px] uppercase ${providerBadge(id)}`}>{id}</span>
              </div>
              <div className="mt-1.5 font-mono text-[10px] text-zinc-400">{state}</div>
              <div className="mt-2 flex gap-1">
                <button type="button" aria-label={`Promote ${id} to primary`} disabled={i === 0} onClick={() => onReorder(move(order, i, 0))} className={btn}>
                  <ChevronsUp className="h-3 w-3" />
                </button>
                <button type="button" aria-label={`Move ${id} earlier`} disabled={i === 0} onClick={() => onReorder(move(order, i, i - 1))} className={btn}>
                  <ChevronUp className="h-3 w-3" />
                </button>
                <button type="button" aria-label={`Move ${id} later`} disabled={i === order.length - 1} onClick={() => onReorder(move(order, i, i + 1))} className={btn}>
                  <ChevronDown className="h-3 w-3" />
                </button>
              </div>
            </motion.li>
          );
        })}
      </ol>
      {overridden && (
        <p className="mt-2 font-mono text-[10px] text-amber-300">
          The running backend is overridden by NEXUS_PROVIDER_ORDER or --provider-order; the saved order applies once that override is removed.
        </p>
      )}
    </div>
  );
}
