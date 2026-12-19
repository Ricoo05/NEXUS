import { useState } from 'react';
import { ArrowRightLeft, RefreshCw, ShieldAlert } from 'lucide-react';
import { api } from '../api';
import { PROVIDER_BORDER_TOP, PROVIDER_IDS, isProviderId, providerText } from '../providers';
import type { FailoverOverview, ProviderId, TaskRecord } from '../types';

interface Props {
  overview: FailoverOverview | null;
  tasks: TaskRecord[];
  onRefresh: () => Promise<void>;
  onNotify: (kind: 'info' | 'error', text: string) => void;
}

export function FailoverPanel({ overview, tasks, onRefresh, onNotify }: Props) {
  const [selectedHandoffId, setSelectedHandoffId] = useState<string | null>(null);
  const [transferTaskId, setTransferTaskId] = useState('');
  const [transferTarget, setTransferTarget] = useState<ProviderId>('claude');
  const [outageProvider, setOutageProvider] = useState<ProviderId>('codex');
  const [outageReason, setOutageReason] = useState('User-reported subscription quota exhaustion');

  if (!overview) {
    return (
      <div className="border border-surface-border bg-surface-1 p-4 font-mono text-xs text-zinc-400">
        Loading Provider Intelligence &amp; Failover registry...
      </div>
    );
  }

  const activeHandoff = overview.handoffs.find((h) => h.id === selectedHandoffId) ?? overview.handoffs[0] ?? null;
  const transferableTasks = tasks.filter((t) => t.status !== 'done' && t.status !== 'cancelled');
  const leadRole = overview.roles.find((r) => r.role === 'lead_engineering_agent');

  const toggleAutoFailover = async () => {
    try {
      await api.updateSettings({ auto_failover: !overview.auto_failover });
      await onRefresh();
      onNotify('info', `Automatic failover ${!overview.auto_failover ? 'ENABLED' : 'DISABLED'}.`);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleTransfer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!transferTaskId) return;
    try {
      await api.transferTask(transferTaskId, transferTarget, 'manual transfer from Failover panel');
      setTransferTaskId('');
      await onRefresh();
      onNotify('info', `Transferred ${transferTaskId} -> ${transferTarget} with handoff package.`);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleReportOutage = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api.reportOutage({
        provider_id: outageProvider,
        state: 'quota_exhausted',
        reason: outageReason,
        confidence: 'user_reported',
        source: 'user_report',
      });
      await onRefresh();
      onNotify('info', `Recorded user-reported outage for ${outageProvider} and reconciled roles/tasks.`);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleRecover = async (id: ProviderId) => {
    try {
      const res = await api.recoverProvider(id, true);
      await onRefresh();
      onNotify('info', res.recovered ? `${id} entered ${res.stage ?? 'available'}.` : `${id} recovery check failed (${res.reason}).`);
    } catch (err) {
      onNotify('error', err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <div className="space-y-4 font-mono text-xs">
      {/* Summary Header */}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <div className="border border-surface-border bg-surface-1 p-3">
          <div className="text-[10px] text-zinc-500">LEAD ENGINEERING AGENT</div>
          <div className="mt-1 text-base font-bold uppercase text-zinc-100">
            {leadRole?.provider ?? 'PAUSED'}
          </div>
        </div>
        <div className="border border-surface-border bg-surface-1 p-3">
          <div className="text-[10px] text-zinc-500">AUTO FAILOVER</div>
          <button
            type="button"
            onClick={() => void toggleAutoFailover()}
            className={`mt-1 rounded-sm border px-2 py-0.5 text-xs font-semibold ${
              overview.auto_failover
                ? 'border-codex/50 bg-codex/10 text-codex'
                : 'border-amber-500/50 bg-amber-500/10 text-amber-300'
            }`}
          >
            {overview.auto_failover ? 'ENABLED' : 'DISABLED'}
          </button>
        </div>
        <div className="border border-surface-border bg-surface-1 p-3">
          <div className="text-[10px] text-zinc-500">HANDOFF PACKAGES</div>
          <div className="mt-1 text-base font-bold text-zinc-100">{overview.handoffs.length}</div>
        </div>
        <div className="border border-surface-border bg-surface-1 p-3">
          <div className="text-[10px] text-zinc-500">THRESHOLDS (WARN / CRIT)</div>
          <div className="mt-1 text-base font-bold text-zinc-100">
            {overview.quota_warning_pct}% / {overview.quota_critical_pct}%
          </div>
        </div>
      </div>

      {/* Live Provider Intelligence Cards */}
      <div className="grid gap-4 md:grid-cols-2">
        {overview.providers.map((p) => {
          const accent = isProviderId(p.id) ? PROVIDER_BORDER_TOP[p.id] : 'border-t-zinc-600';
          return (
            <div key={p.id} className={`border border-surface-border border-t-2 ${accent} bg-surface-1 p-4`}>
              <div className="flex items-center justify-between">
                <span className="text-sm font-bold uppercase text-zinc-100">{p.id}</span>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => void handleRecover(p.id)}
                    className="flex items-center gap-1 rounded-sm border border-codex/40 bg-codex/10 px-2 py-0.5 text-[10px] text-codex hover:bg-codex/20"
                  >
                    <RefreshCw className="h-3 w-3" /> RECOVER
                  </button>
                </div>
              </div>
              <dl className="mt-3 grid grid-cols-2 gap-y-1.5 text-[11px]">
                <dt className="text-zinc-500">Availability</dt>
                <dd className={p.state === 'quota_exhausted' || p.state === 'offline' ? 'text-red-400' : p.state === 'recovering' ? 'text-amber-300' : 'text-zinc-200'}>
                  {p.paused ? 'paused' : p.state}
                </dd>
                <dt className="text-zinc-500">Quota</dt>
                <dd className="text-amber-300">
                  {p.quota_remaining_pct != null ? `${p.quota_remaining_pct}%` : p.quota.toUpperCase()}
                </dd>
                <dt className="text-zinc-500">Confidence / Source</dt>
                <dd className="text-zinc-300">{p.confidence ?? 'unknown'} / {p.source ?? 'unknown'}</dd>
                <dt className="text-zinc-500">Rate Limit</dt>
                <dd>{p.rate_limit_state ?? 'unknown'}</dd>
                <dt className="text-zinc-500">Cooldown Until</dt>
                <dd>{p.cooldown_until ?? 'none'}</dd>
                <dt className="text-zinc-500">Reset At</dt>
                <dd>{p.reset_at ?? 'unknown'}</dd>
                <dt className="text-zinc-500">Recovery Stage</dt>
                <dd>{p.recovery_stage === 1 ? 'gradual (1)' : 'normal (0)'}</dd>
                <dt className="text-zinc-500">Last Error</dt>
                <dd className="truncate text-red-300">{p.last_error ?? 'none'}</dd>
              </dl>
            </div>
          );
        })}
      </div>

      {/* Dynamic Role Matrix & Actions */}
      <div className="grid gap-4 lg:grid-cols-3">
        <div className="border border-surface-border bg-surface-1 p-4">
          <div className="mb-2 font-semibold uppercase text-zinc-300">Dynamic Role Assignments</div>
          <div className="space-y-1.5">
            {overview.roles.map((r) => (
              <div key={r.role} className="flex items-center justify-between border-b border-surface-border/50 pb-1 text-[11px]">
                <span className="text-zinc-400">{r.role}</span>
                <span className={providerText(r.provider)}>
                  {r.provider ?? 'unassigned'}
                </span>
              </div>
            ))}
          </div>
        </div>

        <form onSubmit={handleTransfer} className="space-y-2 border border-surface-border bg-surface-1 p-4">
          <div className="flex items-center gap-1.5 font-semibold uppercase text-zinc-300">
            <ArrowRightLeft className="h-3.5 w-3.5" /> Manual Task Transfer
          </div>
          <select value={transferTaskId} onChange={(e) => setTransferTaskId(e.target.value)} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5">
            <option value="">Select eligible task...</option>
            {transferableTasks.map((t) => (
              <option key={t.id} value={t.id}>{t.id} ({t.provider})</option>
            ))}
          </select>
          <select value={transferTarget} onChange={(e) => setTransferTarget(e.target.value as ProviderId)} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5">
            {PROVIDER_IDS.map((pid) => (
              <option key={pid} value={pid}>{pid}</option>
            ))}
          </select>
          <button type="submit" disabled={!transferTaskId} className="w-full rounded-sm border border-antigravity/50 bg-antigravity/15 py-1.5 text-blue-300 hover:bg-antigravity/25 disabled:opacity-40">
            CREATE HANDOFF &amp; TRANSFER
          </button>
        </form>

        <form onSubmit={handleReportOutage} className="space-y-2 border border-surface-border bg-surface-1 p-4">
          <div className="flex items-center gap-1.5 font-semibold uppercase text-zinc-300">
            <ShieldAlert className="h-3.5 w-3.5 text-amber-400" /> Record User-Reported Outage
          </div>
          <select value={outageProvider} onChange={(e) => setOutageProvider(e.target.value as ProviderId)} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5">
            {PROVIDER_IDS.map((pid) => (
              <option key={pid} value={pid}>{pid}</option>
            ))}
          </select>
          <input value={outageReason} onChange={(e) => setOutageReason(e.target.value)} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5" />
          <button type="submit" className="w-full rounded-sm border border-amber-500/50 bg-amber-500/10 py-1.5 text-amber-300 hover:bg-amber-500/20">
            RECORD &amp; FAIL OVER
          </button>
        </form>
      </div>

      {/* Handoff Packages & Failover Timeline */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="border border-surface-border bg-surface-1 p-4">
          <div className="mb-2 font-semibold uppercase text-zinc-300">Handoff Package Inspector</div>
          {overview.handoffs.length === 0 ? (
            <p className="text-zinc-500">No handoff packages created yet.</p>
          ) : (
            <div className="space-y-2">
              <div className="flex flex-wrap gap-1.5">
                {overview.handoffs.slice(0, 8).map((h) => (
                  <button
                    key={h.id}
                    type="button"
                    onClick={() => setSelectedHandoffId(h.id)}
                    className={`rounded-sm border px-2 py-0.5 text-[10px] ${
                      activeHandoff?.id === h.id ? 'border-antigravity bg-antigravity/15 text-blue-200' : 'border-surface-border bg-surface-0 text-zinc-400'
                    }`}
                  >
                    {h.task_id}: {h.previous_provider}→{h.new_provider ?? 'paused'}
                  </button>
                ))}
              </div>
              {activeHandoff && (
                <pre className="max-h-56 overflow-auto border border-surface-border bg-surface-0 p-2.5 text-[10px] text-zinc-300">
                  {JSON.stringify(activeHandoff, null, 2)}
                </pre>
              )}
            </div>
          )}
        </div>

        <div className="border border-surface-border bg-surface-1 p-4">
          <div className="mb-2 font-semibold uppercase text-zinc-300">Failover &amp; Recovery Timeline</div>
          {overview.events.length === 0 ? (
            <p className="text-zinc-500">No provider transitions recorded yet.</p>
          ) : (
            <div className="max-h-60 space-y-1.5 overflow-y-auto">
              {overview.events.map((ev) => (
                <div key={ev.id} className="border-b border-surface-border/50 pb-1 text-[11px]">
                  <span className="mr-2 text-[10px] text-zinc-500">{ev.ts}</span>
                  <span className="text-zinc-200">{ev.message}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
