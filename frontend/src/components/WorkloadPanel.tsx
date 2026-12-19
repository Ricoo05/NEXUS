import { ShieldCheck } from 'lucide-react';
import { PROVIDER_HEX, PROVIDER_IDS } from '../providers';
import type { AuthCheckReport, ProviderId, ProviderStatus, TaskRecord } from '../types';

interface Props {
  tasks: TaskRecord[];
  providers: ProviderStatus[];
  authReports: Record<string, AuthCheckReport>;
  onRunCheck: () => void;
  checking: boolean;
}

const RUNNING = new Set(['running', 'leased']);
const QUEUED = new Set(['planned', 'ready']);

function mid(value: string, keep = 9): string {
  return value.length <= keep * 2 + 1 ? value : `${value.slice(0, keep)}…${value.slice(-keep)}`;
}

function Flag({ value }: { value: boolean | undefined }) {
  if (value === undefined) return <span className="text-zinc-600">not checked</span>;
  return <span className={value ? 'text-codex' : 'text-red-300'}>{String(value)}</span>;
}

/** Live workload per provider, a worktree topology mini-map, and the exact zero-token `--check` isolation fields. */
export function WorkloadPanel({ tasks, providers, authReports, onRunCheck, checking }: Props) {
  const lanes = PROVIDER_IDS.map((id) => {
    const mine = tasks.filter((t) => t.provider === id);
    return {
      id,
      running: mine.filter((t) => RUNNING.has(t.status)).length,
      queued: mine.filter((t) => QUEUED.has(t.status)).length,
      done: mine.filter((t) => t.status === 'done').length,
      worktrees: Array.from(new Set(mine.filter((t) => t.worktree && !['done', 'cancelled'].includes(t.status)).map((t) => t.worktree as string))),
    };
  });
  const maxLoad = Math.max(1, ...lanes.map((l) => l.running + l.queued));

  return (
    <section aria-label="Workload and isolation" className="space-y-3 border-t border-surface-border px-3 py-3">
      <h2 className="font-mono text-[10px] font-semibold uppercase tracking-[0.18em] text-zinc-400">Workload Allocation</h2>
      <ul className="space-y-1.5">
        {lanes.map((l) => (
          <li key={l.id} data-testid={`load-${l.id}`}>
            <div className="flex items-center justify-between font-mono text-[10px]">
              <span style={{ color: PROVIDER_HEX[l.id] }}>{l.id.toUpperCase()}</span>
              <span className="tabular-nums text-zinc-400">RUN {l.running} · Q {l.queued} · DONE {l.done}</span>
            </div>
            <div className="mt-0.5 h-1 bg-surface-2">
              <div className="h-full" style={{ width: `${((l.running + l.queued) / maxLoad) * 100}%`, background: PROVIDER_HEX[l.id], opacity: 0.8 }} />
            </div>
          </li>
        ))}
      </ul>

      <div>
        <div className="mb-1 font-mono text-[9px] uppercase tracking-wider text-zinc-600">Worktree topology</div>
        <svg viewBox="0 0 240 64" className="w-full" role="img" aria-label="Worktree topology">
          <circle cx="120" cy="8" r="4" fill="#A1A1AA" />
          {lanes.map((l, i) => {
            const x = 40 + i * 80;
            return (
              <g key={l.id}>
                <line x1="120" y1="8" x2={x} y2="30" stroke={PROVIDER_HEX[l.id]} strokeOpacity={l.running ? 0.9 : 0.3} strokeDasharray={l.running ? '3 3' : undefined} />
                <circle cx={x} cy="30" r="5" fill="#0D1119" stroke={PROVIDER_HEX[l.id]} />
                {l.worktrees.slice(0, 3).map((w, j) => (
                  <g key={w}>
                    <line x1={x} y1="35" x2={x - 12 + j * 12} y2="54" stroke={PROVIDER_HEX[l.id]} strokeOpacity="0.4" />
                    <rect x={x - 15 + j * 12} y="52" width="6" height="6" fill={PROVIDER_HEX[l.id]} opacity="0.8">
                      <title>{w}</title>
                    </rect>
                  </g>
                ))}
              </g>
            );
          })}
        </svg>
        {lanes.every((l) => l.worktrees.length === 0) && <div className="font-mono text-[9px] text-zinc-600">No active worktrees yet.</div>}
      </div>

      <div>
        <div className="mb-1 flex items-center justify-between">
          <h3 className="flex items-center gap-1 font-mono text-[10px] font-semibold uppercase tracking-[0.18em] text-zinc-400">
            <ShieldCheck className="h-3 w-3" /> Isolation
          </h3>
          <button
            type="button"
            onClick={onRunCheck}
            disabled={checking}
            className="border border-surface-border bg-surface-2 px-1.5 py-0.5 font-mono text-[9px] text-zinc-300 hover:text-white disabled:opacity-50"
          >
            {checking ? 'CHECKING…' : 'RUN --CHECK'}
          </button>
        </div>
        <ul className="space-y-1.5">
          {PROVIDER_IDS.map((id: ProviderId) => {
            const r = authReports[id];
            const p = providers.find((x) => x.id === id);
            return (
              <li key={id} data-testid={`isolation-${id}`} className="border border-surface-border/70 bg-surface-0/60 px-2 py-1.5 font-mono text-[10px]">
                <div className="flex justify-between">
                  <span style={{ color: PROVIDER_HEX[id] }}>{id.toUpperCase()}</span>
                  <span className="text-zinc-400">{r ? r.authentication : 'not checked'}</span>
                </div>
                <dl className="mt-0.5 grid grid-cols-[auto_1fr] gap-x-2 gap-y-px text-zinc-500">
                  <dt>Profile</dt>
                  <dd className="truncate text-right text-zinc-300">{r?.profile_name ?? '—'}</dd>
                  <dt>AppContainer SID</dt>
                  <dd className="truncate text-right text-zinc-300" title={r?.appcontainer_sid}>{r?.appcontainer_sid ? mid(r.appcontainer_sid) : '—'}</dd>
                  <dt>paid_api_env_stripped</dt>
                  <dd className="text-right"><Flag value={r?.paid_api_env_stripped} /></dd>
                  <dt>credentials_copied</dt>
                  <dd className="text-right"><Flag value={r?.credentials_copied} /></dd>
                  <dt>billing</dt>
                  <dd className="text-right text-amber-300">{(p?.billing ?? 'unknown').toUpperCase()}</dd>
                </dl>
                {r?.error && <div className="mt-0.5 truncate text-red-300/80">{r.error}</div>}
              </li>
            );
          })}
        </ul>
      </div>
    </section>
  );
}
