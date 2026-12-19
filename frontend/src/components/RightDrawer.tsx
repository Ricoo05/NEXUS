import { useMemo, useState } from 'react';
import {
  AlertOctagon,
  ArrowDown,
  ArrowUp,
  FlaskConical,
  Pause,
  Play,
  RefreshCw,
  ShieldCheck,
  X,
} from 'lucide-react';
import { api } from '../api';
import { providerDisplay } from '../models';
import { PROVIDER_DOT, PROVIDER_IDS } from '../providers';
import type {
  AuthCheckReport,
  DryRunPlan,
  FailoverOverview,
  GitStatus,
  IsolationReport,
  NexusEvent,
  NexusStatus,
  ProviderId,
} from '../types';
import type { FileDiffCard } from '../v2Types';
import { PluginsPanel } from './PluginsPanel';
import { SecurityPills } from './SecurityPills';

export type DrawerTab = 'diffs' | 'failover' | 'security' | 'plugins' | 'logs';

interface Props {
  open: boolean;
  tab: DrawerTab;
  onTabChange: (tab: DrawerTab) => void;
  onClose: () => void;
  status: NexusStatus | null;
  gitStatus: GitStatus | null;
  selectedDiff: FileDiffCard | null;
  onRefreshGit: () => void;
  failover: FailoverOverview | null;
  providerOrder: ProviderId[];
  onReorderProviders: (next: ProviderId[]) => Promise<void>;
  onToggleAutoFailover: () => Promise<void>;
  freshChatPerTopic: boolean;
  onToggleFreshChatPerTopic: () => Promise<void>;
  onPauseProvider: (id: ProviderId) => Promise<void>;
  onResumeProvider: (id: ProviderId) => Promise<void>;
  authReports: Record<string, AuthCheckReport>;
  onRunAuthCheck: () => Promise<void>;
  isolation: IsolationReport | null;
  onRunIsolationProbe: () => Promise<void>;
  probing: boolean;
  events: NexusEvent[];
  streamMode: string;
  onGlobalControl: (action: 'pause' | 'resume' | 'estop') => Promise<void>;
  onNotify: (kind: 'info' | 'error', text: string) => void;
  authRequired?: boolean;
  onSignOut?: () => Promise<void>;
}

const TABS: Array<{ id: DrawerTab; label: string }> = [
  { id: 'diffs', label: 'Diffs' },
  { id: 'failover', label: 'Failover' },
  { id: 'security', label: 'Security' },
  { id: 'plugins', label: 'Plugins' },
  { id: 'logs', label: 'Logs' },
];

export function RightDrawer(props: Props) {
  const { open, tab, onTabChange, onClose } = props;
  const [dryRun, setDryRun] = useState<DryRunPlan | null>(null);
  const [checkingAuth, setCheckingAuth] = useState(false);
  const [evFilter, setEvFilter] = useState<string>('all');

  const filteredEvents = useMemo(() => {
    const rev = [...props.events].reverse();
    if (evFilter === 'all') return rev.slice(0, 120);
    return rev.filter((e) => e.provider === evFilter || e.severity === evFilter).slice(0, 120);
  }, [props.events, evFilter]);

  if (!open) return null;

  const moveProvider = (index: number, delta: -1 | 1) => {
    const target = index + delta;
    if (target < 0 || target >= props.providerOrder.length) return;
    const copy = [...props.providerOrder];
    [copy[index], copy[target]] = [copy[target], copy[index]];
    void props.onReorderProviders(copy);
  };

  const runDryRun = async (id: ProviderId) => {
    try {
      setDryRun(await api.dryRunFailover(id));
    } catch (err) {
      props.onNotify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleAuthCheck = async () => {
    setCheckingAuth(true);
    try {
      await props.onRunAuthCheck();
    } finally {
      setCheckingAuth(false);
    }
  };

  const providers = props.failover?.providers ?? props.status?.providers ?? [];

  return (
    <aside
      aria-label="System and failover drawer"
      className="flex h-full w-[400px] max-w-[92vw] shrink-0 flex-col border-l border-nx-line2 bg-nx-panel"
    >
      {/* Header */}
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-nx-line px-3">
        <div className="flex items-center gap-1">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => onTabChange(t.id)}
              className={`rounded-md px-2.5 py-1 text-[12px] font-medium transition-colors ${
                tab === t.id ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
              }`}
            >
              {t.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close drawer"
          className="rounded-md p-1.5 text-zinc-400 transition-colors hover:bg-white/5 hover:text-zinc-100"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Body */}
      <div className="min-h-0 flex-1 overflow-y-auto p-3.5 text-[12.5px] text-zinc-300">
        {tab === 'diffs' && (
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">Live Repository Diffs</span>
              <button
                type="button"
                onClick={props.onRefreshGit}
                className="inline-flex items-center gap-1 rounded px-2 py-1 text-[11px] text-zinc-400 hover:bg-white/5 hover:text-zinc-100"
              >
                <RefreshCw className="h-3 w-3" /> Refresh
              </button>
            </div>

            {props.selectedDiff && (
              <div className="rounded-lg border border-nx-line2 bg-nx-panel">
                <div className="flex items-center justify-between border-b border-nx-line px-3 py-2 font-mono text-[11px]">
                  <span className="truncate text-zinc-200">{props.selectedDiff.path}</span>
                  <span className="shrink-0 space-x-1.5">
                    <span className="text-emerald-400">+{props.selectedDiff.additions}</span>
                    <span className="text-red-400">-{props.selectedDiff.deletions}</span>
                  </span>
                </div>
                <pre className="max-h-72 overflow-auto p-2.5 font-mono text-[11px] leading-relaxed">
                  {props.selectedDiff.diff.split('\n').map((l, i) => (
                    <div
                      key={i}
                      className={
                        l.startsWith('+') && !l.startsWith('+++')
                          ? 'bg-emerald-500/10 text-emerald-300'
                          : l.startsWith('-') && !l.startsWith('---')
                          ? 'bg-red-500/10 text-red-300'
                          : l.startsWith('@@')
                          ? 'text-sky-400'
                          : 'text-zinc-400'
                      }
                    >
                      {l || ' '}
                    </div>
                  ))}
                </pre>
              </div>
            )}

            {props.gitStatus?.available ? (
              <div className="space-y-3">
                <div className="rounded-lg border border-nx-line2 bg-nx-raised p-3 font-mono text-[11px]">
                  <div className="text-zinc-400">
                    branch: <span className="text-zinc-100">{props.gitStatus.branch ?? 'unknown'}</span>
                  </div>
                  <div className="mt-1 truncate text-zinc-400">{props.gitStatus.repo_path}</div>
                </div>

                <div>
                  <div className="mb-1.5 text-[11px] font-medium text-zinc-400">
                    Changed files ({props.gitStatus.changed_files?.length ?? 0})
                  </div>
                  {props.gitStatus.changed_files?.length ? (
                    <ul className="space-y-1 rounded-lg border border-nx-line2 bg-nx-panel p-2 font-mono text-[11px]">
                      {props.gitStatus.changed_files.map((f) => (
                        <li key={f} className="truncate text-zinc-300">{f}</li>
                      ))}
                    </ul>
                  ) : (
                    <div className="rounded-lg border border-nx-line2 bg-nx-panel p-3 text-xs text-zinc-400">
                      Working tree is clean.
                    </div>
                  )}
                </div>

                {props.gitStatus.diff && (
                  <pre className="max-h-96 overflow-auto rounded-lg border border-nx-line2 bg-nx-panel p-2.5 font-mono text-[10.5px] leading-relaxed">
                    {props.gitStatus.diff.split('\n').slice(0, 300).map((l, i) => (
                      <div
                        key={i}
                        className={
                          l.startsWith('+') && !l.startsWith('+++')
                            ? 'bg-emerald-500/10 text-emerald-300'
                            : l.startsWith('-') && !l.startsWith('---')
                            ? 'bg-red-500/10 text-red-300'
                            : l.startsWith('@@')
                            ? 'text-sky-400'
                            : 'text-zinc-400'
                        }
                      >
                        {l || ' '}
                      </div>
                    ))}
                  </pre>
                )}
              </div>
            ) : (
              <div className="rounded-lg border border-nx-line2 bg-nx-panel p-3 text-xs text-zinc-400">
                {props.gitStatus?.reason ?? 'No repository selected or Git metadata unavailable.'}
              </div>
            )}
          </div>
        )}

        {tab === 'failover' && (
          <div className="space-y-4">
            {/* Fresh Chat Per Topic Setting */}
            <div className="rounded-lg border border-nx-line2 bg-nx-raised p-3">
              <div className="flex items-center justify-between gap-2">
                <div>
                  <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">Fresh Chat Per Topic</div>
                  <div className="mt-0.5 text-[11px] text-zinc-400">
                    Detect topic shifts cleanly and drop stale context.
                  </div>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={props.freshChatPerTopic}
                  aria-label="Fresh chat per topic"
                  onClick={() => void props.onToggleFreshChatPerTopic()}
                  className={`shrink-0 rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                    props.freshChatPerTopic
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                      : 'border-zinc-600 bg-zinc-800 text-zinc-400'
                  }`}
                >
                  {props.freshChatPerTopic ? 'ON' : 'OFF'}
                </button>
              </div>
            </div>

            {/* Priority Chain */}
            <div className="rounded-lg border border-nx-line2 bg-nx-raised p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">Failover Priority</span>
                <button
                  type="button"
                  onClick={() => void props.onToggleAutoFailover()}
                  className={`rounded-full border px-2 py-0.5 font-mono text-[10px] ${
                    props.failover?.auto_failover
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
                      : 'border-zinc-600 bg-zinc-800 text-zinc-400'
                  }`}
                >
                  auto: {props.failover?.auto_failover ? 'ON' : 'OFF'}
                </button>
              </div>
              <div className="space-y-1.5">
                {props.providerOrder.map((pid, idx) => (
                  <div key={pid} className="flex items-center justify-between rounded-md border border-nx-line2 bg-nx-panel px-2.5 py-1.5">
                    <span className="inline-flex items-center gap-2 text-[12px] text-zinc-200">
                      <span className="font-mono text-[10px] text-zinc-400">{idx + 1}</span>
                      <span className={`h-2 w-2 rounded-full ${PROVIDER_DOT[pid]}`} />
                      {providerDisplay(pid)}
                    </span>
                    <div className="flex items-center gap-0.5">
                      <button
                        type="button"
                        disabled={idx === 0}
                        onClick={() => moveProvider(idx, -1)}
                        aria-label={`Move ${pid} up`}
                        className="rounded p-1 text-zinc-400 hover:bg-white/5 hover:text-zinc-100 disabled:opacity-30"
                      >
                        <ArrowUp className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        disabled={idx === props.providerOrder.length - 1}
                        onClick={() => moveProvider(idx, 1)}
                        aria-label={`Move ${pid} down`}
                        className="rounded p-1 text-zinc-400 hover:bg-white/5 hover:text-zinc-100 disabled:opacity-30"
                      >
                        <ArrowDown className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
              <button
                type="button"
                onClick={() => void runDryRun(props.providerOrder[0] ?? 'claude')}
                className="mt-2.5 inline-flex w-full items-center justify-center gap-1.5 rounded-md border border-nx-line3 bg-nx-hi px-2.5 py-1.5 text-[11.5px] text-zinc-200 hover:bg-nx-hover"
              >
                <FlaskConical className="h-3.5 w-3.5" /> Simulate Failover Dry-Run
              </button>
              {dryRun && (
                <div className="mt-2 rounded border border-nx-line2 bg-nx-panel p-2 font-mono text-[10.5px] text-zinc-400">
                  If <span className="text-zinc-100">{dryRun.provider_id}</span> drops → eligible:{' '}
                  <span className="text-emerald-300">{dryRun.eligible_after.join(', ') || 'none'}</span>
                </div>
              )}
            </div>

            {/* Provider Quota / Billing (HONEST — never invent %) */}
            <div className="space-y-2">
              <div className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">
                Providers &amp; Quota Telemetry
              </div>
              {PROVIDER_IDS.map((pid) => {
                const p = providers.find((x) => x.id === pid);
                const quotaLabel = p?.quota_remaining_pct != null ? `${p.quota_remaining_pct}%` : (p?.quota || 'UNKNOWN').toUpperCase();
                const billingLabel = (p?.billing || 'UNKNOWN').toUpperCase();
                return (
                  <div key={pid} className="rounded-lg border border-nx-line2 bg-nx-raised p-3">
                    <div className="flex items-center justify-between">
                      <span className="inline-flex items-center gap-2 font-medium text-zinc-100">
                        <span className={`h-2 w-2 rounded-full ${PROVIDER_DOT[pid]}`} />
                        {providerDisplay(pid)}
                      </span>
                      <div className="flex items-center gap-1.5">
                        <span className="font-mono text-[10px] text-zinc-400">{p?.state ?? 'unknown'}</span>
                        {p?.paused ? (
                          <button
                            type="button"
                            onClick={() => void props.onResumeProvider(pid)}
                            className="inline-flex items-center gap-1 rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] text-emerald-300"
                          >
                            <Play className="h-2.5 w-2.5" /> Resume
                          </button>
                        ) : (
                          <button
                            type="button"
                            onClick={() => void props.onPauseProvider(pid)}
                            className="inline-flex items-center gap-1 rounded border border-nx-line3 bg-nx-panel px-1.5 py-0.5 text-[10px] text-zinc-300 hover:text-white"
                          >
                            <Pause className="h-2.5 w-2.5" /> Pause
                          </button>
                        )}
                      </div>
                    </div>
                    <div className="mt-2 grid grid-cols-2 gap-2 font-mono text-[10.5px]">
                      <div className="rounded border border-nx-line bg-nx-panel px-2 py-1.5">
                        <div className="text-[9.5px] text-zinc-400">QUOTA</div>
                        <div className="mt-0.5 text-zinc-200">{quotaLabel}</div>
                      </div>
                      <div className="rounded border border-nx-line bg-nx-panel px-2 py-1.5">
                        <div className="text-[9.5px] text-zinc-400">BILLING</div>
                        <div className="mt-0.5 text-zinc-200">{billingLabel}</div>
                      </div>
                    </div>
                  </div>
                );
              })}
              <div className="text-[11px] leading-snug text-zinc-400">
                Quota percentages are only displayed when officially exposed by provider telemetry; otherwise shown honestly as <code className="font-mono text-zinc-400">UNKNOWN</code>.
              </div>
            </div>
          </div>
        )}

        {tab === 'security' && (
          <div className="space-y-4">
            <div className="rounded-lg border border-nx-line2 bg-nx-raised p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">Emergency Controls</span>
                <span className={`font-mono text-[10px] ${props.status?.dispatch_ready ? 'text-emerald-400' : 'text-amber-300'}`}>
                  {props.status?.dispatch_ready ? 'DISPATCH READY' : 'FAIL-CLOSED'}
                </span>
              </div>
              <div className="grid grid-cols-3 gap-1.5">
                <button
                  type="button"
                  onClick={() => void props.onGlobalControl('pause')}
                  className="inline-flex items-center justify-center gap-1 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1.5 text-[11px] font-medium text-amber-200"
                >
                  <Pause className="h-3 w-3" /> Pause
                </button>
                <button
                  type="button"
                  onClick={() => void props.onGlobalControl('resume')}
                  className="inline-flex items-center justify-center gap-1 rounded-md border border-emerald-500/30 bg-emerald-500/10 px-2 py-1.5 text-[11px] font-medium text-emerald-200"
                >
                  <Play className="h-3 w-3" /> Resume
                </button>
                <button
                  type="button"
                  onClick={() => void props.onGlobalControl('estop')}
                  className="inline-flex items-center justify-center gap-1 rounded-md border border-red-500/40 bg-red-500/15 px-2 py-1.5 text-[11px] font-medium text-red-200"
                >
                  <AlertOctagon className="h-3 w-3" /> E-Stop
                </button>
              </div>
              <div className="mt-2 font-mono text-[10px] text-zinc-400">
                reason: {props.status?.dispatch_reason ?? 'unknown'} · paid_api_fallback:{' '}
                <span className={props.status?.paid_api_fallback ? 'text-red-300' : 'text-emerald-400'}>
                  {String(Boolean(props.status?.paid_api_fallback))}
                </span>
              </div>
            </div>

            <div className="space-y-2">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] font-medium uppercase tracking-wider text-zinc-400">AppContainer Isolation</span>
                <div className="flex items-center gap-1.5">
                  {props.authRequired && props.onSignOut && (
                    <button
                      type="button"
                      onClick={() => void props.onSignOut?.()}
                      className="rounded border border-nx-line3 bg-nx-panel px-2 py-1 text-[11px] text-zinc-200 hover:bg-nx-hover"
                    >
                      Sign out
                    </button>
                  )}
                  <button
                    type="button"
                    disabled={checkingAuth}
                    onClick={() => void handleAuthCheck()}
                    className="inline-flex items-center gap-1 rounded border border-nx-line3 bg-nx-hi px-2 py-1 text-[11px] text-zinc-200 hover:bg-nx-hover disabled:opacity-50"
                  >
                    <ShieldCheck className="h-3 w-3" /> {checkingAuth ? 'Checking…' : 'Run Check'}
                  </button>
                </div>
              </div>
              {PROVIDER_IDS.map((pid) => {
                const p = providers.find((x) => x.id === pid) ?? {
                  id: pid,
                  state: 'unknown',
                  installed: false,
                  authentication: 'unknown',
                  version: 'unknown',
                  quota: 'unknown',
                  billing: 'unknown',
                  paused: false,
                  cooldown_until: null,
                  last_error: null,
                  last_checked_at: null,
                };
                return (
                  <div key={pid} className="rounded-lg border border-nx-line2 bg-nx-raised p-3">
                    <div className="mb-2 flex items-center gap-2 text-[12px] font-medium text-zinc-100">
                      <span className={`h-2 w-2 rounded-full ${PROVIDER_DOT[pid]}`} />
                      {providerDisplay(pid)}
                    </div>
                    <SecurityPills report={props.authReports[pid]} provider={p} />
                  </div>
                );
              })}
            </div>

            <div className="rounded-lg border border-nx-line2 bg-nx-raised p-3">
              <div className="mb-2 flex items-center justify-between">
                <span className="text-[11px] font-medium text-zinc-400">Boundary Self-Test</span>
                <button
                  type="button"
                  disabled={props.probing}
                  onClick={() => void props.onRunIsolationProbe()}
                  className="rounded border border-nx-line3 bg-nx-panel px-2 py-1 text-[11px] text-zinc-200 hover:bg-nx-hover disabled:opacity-50"
                >
                  {props.probing ? 'Probing…' : 'Run Probe'}
                </button>
              </div>
              {props.isolation && (
                <pre className="max-h-48 overflow-auto rounded border border-nx-line bg-nx-sunk p-2 font-mono text-[10px] text-zinc-400">
                  {JSON.stringify(props.isolation, null, 2)}
                </pre>
              )}
            </div>
          </div>
        )}

        {tab === 'plugins' && <PluginsPanel onNotify={props.onNotify} />}

        {tab === 'logs' && (
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <span className="font-mono text-[10.5px] text-zinc-400">stream: {props.streamMode}</span>
              <div className="flex items-center gap-1">
                {['all', 'claude', 'antigravity', 'codex', 'error'].map((f) => (
                  <button
                    key={f}
                    type="button"
                    onClick={() => setEvFilter(f)}
                    className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                      evFilter === f ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
                    }`}
                  >
                    {f}
                  </button>
                ))}
              </div>
            </div>
            <div className="space-y-1 font-mono text-[10.5px]">
              {filteredEvents.length === 0 ? (
                <div className="rounded-lg border border-nx-line2 bg-nx-panel p-3 text-zinc-400">No events recorded yet.</div>
              ) : (
                filteredEvents.map((e) => (
                  <div key={e.id} className="rounded border border-nx-line bg-nx-panel px-2.5 py-1.5">
                    <div className="flex items-center justify-between text-[9.5px] text-zinc-400">
                      <span>{e.event_type}</span>
                      <span>{e.provider ?? 'system'}</span>
                    </div>
                    <div className={`mt-0.5 break-words ${e.severity === 'error' || e.severity === 'critical' ? 'text-red-300' : e.severity === 'warning' ? 'text-amber-300' : 'text-zinc-300'}`}>
                      {e.message}
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        )}
      </div>
    </aside>
  );
}
