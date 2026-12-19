import { Ban, Box, CheckCircle2, CircleHelp, KeyRound, ShieldOff } from 'lucide-react';
import type { AuthCheckReport, ProviderStatus } from '../types';

type Tone = 'ok' | 'bad' | 'warn' | 'idle';
const TONE: Record<Tone, string> = {
  ok: 'border-codex/40 bg-codex/10 text-codex',
  bad: 'border-red-500/40 bg-red-500/10 text-red-300',
  warn: 'border-amber-500/40 bg-amber-500/10 text-amber-300',
  idle: 'border-surface-border bg-surface-2 text-zinc-400',
};

function Pill({ tone, icon, children, title }: { tone: Tone; icon: React.ReactNode; children: React.ReactNode; title?: string }) {
  return (
    <span title={title} className={`inline-flex items-center gap-1 rounded-sm border px-1.5 py-0.5 font-mono text-[10px] ${TONE[tone]}`}>
      {icon}
      {children}
    </span>
  );
}

/**
 * Security pills come straight from the backend zero-token `--check` report. Anything the report does not
 * state is shown as unverified/not checked — a pill is never green by assumption.
 */
export function SecurityPills({ report, provider }: { report?: AuthCheckReport; provider: ProviderStatus }) {
  const icon = 'h-3 w-3';
  const checked = !!report;
  const auth = report?.authentication;
  const authPill = !checked ? (
    <Pill key="auth" tone="idle" icon={<CircleHelp className={icon} />}>NOT CHECKED</Pill>
  ) : auth === 'signed_in' ? (
    <Pill key="auth" tone="ok" icon={<CheckCircle2 className={icon} />}>signed_in</Pill>
  ) : auth === 'signed_out' ? (
    <Pill key="auth" tone="bad" icon={<ShieldOff className={icon} />}>signed_out</Pill>
  ) : auth === 'unsupported_auth_method' ? (
    <Pill key="auth" tone="bad" icon={<Ban className={icon} />} title={`auth method: ${report?.auth_method ?? 'unknown'}`}>
      wrong auth method
    </Pill>
  ) : (
    <Pill key="auth" tone="warn" icon={<CircleHelp className={icon} />}>auth unknown</Pill>
  );

  const isolated = !!report?.appcontainer_sid && !report?.error;
  return (
    <div className="space-y-1.5" data-testid={`security-${provider.id}`}>
      <div className="flex flex-wrap gap-1.5">
        {authPill}
        {isolated ? (
          <Pill tone="ok" icon={<Box className={icon} />} title={report?.profile_name}>isolated AppContainer</Pill>
        ) : (
          <Pill tone="idle" icon={<Box className={icon} />}>isolation unverified</Pill>
        )}
        {report?.credentials_copied === false ? (
          <Pill tone="ok" icon={<KeyRound className={icon} />}>credentials_copied: false</Pill>
        ) : report?.credentials_copied === true ? (
          <Pill tone="bad" icon={<KeyRound className={icon} />}>credentials_copied: true</Pill>
        ) : (
          <Pill tone="idle" icon={<KeyRound className={icon} />}>credentials: unverified</Pill>
        )}
        {report?.paid_api_env_stripped === true ? (
          <Pill tone="ok" icon={<Ban className={icon} />}>paid_api_env_stripped: true</Pill>
        ) : (
          <Pill tone="idle" icon={<Ban className={icon} />}>paid env: unverified</Pill>
        )}
        <Pill tone={provider.billing === 'unknown' ? 'warn' : 'idle'} icon={<CircleHelp className={icon} />}>
          billing: {provider.billing}
        </Pill>
      </div>
      {report && (
        <div className="font-mono text-[10px] tabular-nums text-zinc-400">
          {report.appcontainer_sid && <span>SID {report.appcontainer_sid} · </span>}
          {report.exit_code !== undefined && <span>exit {report.exit_code} · </span>}
          {report.timed_out !== undefined && <span>timed_out {String(report.timed_out)} · </span>}
          {report.checked_at && <span>{report.checked_at}</span>}
          {report.error && <div className="mt-0.5 truncate text-red-300/80">{report.error}</div>}
        </div>
      )}
    </div>
  );
}
