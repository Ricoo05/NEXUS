import { AnimatePresence, motion } from 'motion/react';
import { ArrowRightLeft, FolderGit2, Lock, ShieldCheck, Timer, X } from 'lucide-react';
import { PROVIDER_IDS, providerBadge, providerHex } from '../providers';
import { formatElapsed, useNow } from '../hooks/useNow';
import type { HandoffRecord, ProviderId, ProviderStatus, TaskRecord } from '../types';

export type InspectorSelection =
  | { kind: 'task'; task: TaskRecord }
  | { kind: 'provider'; provider: string }
  | { kind: 'coordinator' }
  | null;

interface Props {
  selection: InspectorSelection;
  tasks: TaskRecord[];
  providers: ProviderStatus[];
  handoffs: HandoffRecord[];
  checkpoints: Array<Record<string, unknown>>;
  dispatchReady: boolean;
  dispatchReason: string;
  onClose: () => void;
  onReassign: (taskId: string, provider: ProviderId) => void;
  onCancel: (taskId: string) => void;
}

const row = 'flex items-start justify-between gap-3 border-b border-surface-border/60 py-1.5';

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className={row}>
      <dt className="shrink-0 text-[10px] uppercase tracking-wider text-zinc-500">{label}</dt>
      <dd className="min-w-0 break-words text-right font-mono text-[11px] text-zinc-200">{children}</dd>
    </div>
  );
}

function TaskBody({ task, handoffs, checkpoints, onReassign, onCancel }: Pick<Props, 'handoffs' | 'checkpoints' | 'onReassign' | 'onCancel'> & { task: TaskRecord }) {
  const running = task.status === 'running' || task.status === 'leased';
  const now = useNow(running);
  const sinceUpdate = now - Date.parse(task.updated_at);
  const lastHandoff = handoffs.find((h) => h.task_id === task.id) ?? null;
  const checkpoint = checkpoints.find((c) => c.task_id === task.id) as { summary?: string; provider?: string } | undefined;
  return (
    <>
      <p className="text-xs leading-relaxed text-zinc-300">{task.objective}</p>
      <dl className="mt-3">
        <Field label="Assigned provider">
          <span className={`rounded-sm border px-1.5 py-0.5 text-[10px] uppercase ${providerBadge(task.provider)}`}>{task.provider}</span>
        </Field>
        <Field label="Status">{task.status}</Field>
        <Field label="Worktree">{task.worktree ?? 'not created (dispatch is fail-closed)'}</Field>
        <Field label="Branch / base">{task.branch ?? '—'} · {task.base_sha ? task.base_sha.slice(0, 10) : '—'}</Field>
        <Field label="Elapsed">
          <span className="inline-flex items-center gap-1 tabular-nums">
            <Timer className="h-3 w-3 text-zinc-500" />
            {running ? `${formatElapsed(sinceUpdate)} since last update` : `${formatElapsed(task.duration_ms)} recorded`}
          </span>
        </Field>
        <Field label="Exit code">not recorded by coordinator</Field>
        <Field label="Retries / failovers">{task.retries}/{task.max_retries} · {task.failover_count}</Field>
        <Field label="Routing">{task.routing_reason || 'n/a'}</Field>
        <Field label="Dependencies">{task.dependencies.join(', ') || 'none'}</Field>
      </dl>

      <div className="mt-4">
        <div className="mb-1.5 flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-zinc-500">
          <Lock className="h-3 w-3" /> Scope guard
        </div>
        <div className="space-y-1 font-mono text-[11px]">
          <div><span className="text-codex">ALLOW</span> {task.allowed_paths.join('  ') || '— none —'}</div>
          <div><span className="text-red-400">DENY</span> {task.excluded_paths.join('  ') || '— none —'}</div>
        </div>
      </div>

      <div className="mt-4">
        <div className="mb-1.5 flex items-center gap-1.5 text-[10px] uppercase tracking-wider text-zinc-500">
          <FolderGit2 className="h-3 w-3" /> Handoff checkpoint
        </div>
        {lastHandoff || checkpoint ? (
          <div className="space-y-1 text-[11px] text-zinc-300">
            {lastHandoff && (
              <div className="font-mono">
                <span style={{ color: providerHex(lastHandoff.previous_provider) }}>{lastHandoff.previous_provider}</span>
                {' → '}
                <span style={{ color: providerHex(lastHandoff.new_provider) }}>{lastHandoff.new_provider ?? 'paused'}</span>
                <span className="text-zinc-500"> · {lastHandoff.status}</span>
              </div>
            )}
            {lastHandoff && <div className="text-zinc-400">{lastHandoff.failover_reason}</div>}
            {lastHandoff?.remaining_work && <div><span className="text-zinc-500">Remaining:</span> {lastHandoff.remaining_work}</div>}
            {checkpoint?.summary && <div><span className="text-zinc-500">Checkpoint:</span> {checkpoint.summary}</div>}
          </div>
        ) : (
          <p className="text-[11px] text-zinc-500">No handoff or checkpoint recorded for this task.</p>
        )}
      </div>

      <div className="mt-5 flex flex-wrap items-center gap-2">
        <span className="text-[10px] uppercase tracking-wider text-zinc-500">Reassign</span>
        {PROVIDER_IDS.filter((p) => p !== task.provider).map((p) => (
          <button
            key={p}
            type="button"
            onClick={() => onReassign(task.id, p)}
            className={`inline-flex items-center gap-1 rounded-sm border px-2 py-1 font-mono text-[10px] uppercase hover:brightness-125 ${providerBadge(p)}`}
          >
            <ArrowRightLeft className="h-3 w-3" /> {p}
          </button>
        ))}
        <button
          type="button"
          onClick={() => onCancel(task.id)}
          className="ml-auto rounded-sm border border-red-500/40 bg-red-500/10 px-2 py-1 font-mono text-[10px] text-red-300 hover:bg-red-500/20"
        >
          CANCEL TASK
        </button>
      </div>
    </>
  );
}

export function InspectorDrawer(props: Props) {
  const { selection, tasks, providers, onClose } = props;
  let title = '';
  let subtitle = '';
  let body: React.ReactNode = null;

  if (selection?.kind === 'task') {
    title = selection.task.id;
    subtitle = 'Task';
    body = (
      <TaskBody
        task={selection.task}
        handoffs={props.handoffs}
        checkpoints={props.checkpoints}
        onReassign={props.onReassign}
        onCancel={props.onCancel}
      />
    );
  } else if (selection?.kind === 'provider') {
    const p = providers.find((x) => x.id === selection.provider);
    const mine = tasks.filter((t) => t.provider === selection.provider);
    title = selection.provider;
    subtitle = 'Worker lane';
    body = (
      <dl>
        <Field label="State">{p?.paused ? 'paused' : p?.state ?? 'unknown'}</Field>
        <Field label="Installed / auth">{p?.installed ? 'yes' : 'no'} · {p?.authentication ?? 'unknown'}</Field>
        <Field label="Quota">
          {p?.quota_remaining_pct != null ? `${p.quota_remaining_pct}% (${p.confidence ?? 'unknown'})` : 'UNKNOWN'}
        </Field>
        <Field label="Billing">{(p?.billing ?? 'unknown').toUpperCase()}</Field>
        <Field label="Cooldown">{p?.cooldown_until ?? 'none'}</Field>
        <Field label="Last error">{p?.last_error ?? 'none'}</Field>
        <Field label="Tasks">{mine.length} ({mine.filter((t) => t.status === 'running' || t.status === 'leased').length} running)</Field>
      </dl>
    );
  } else if (selection?.kind === 'coordinator') {
    title = 'NEXUS Hub';
    subtitle = 'Coordinator';
    body = (
      <dl>
        <Field label="Dispatch">{props.dispatchReady ? 'ready' : `fail-closed (${props.dispatchReason})`}</Field>
        <Field label="Tasks in ledger">{tasks.length}</Field>
        <Field label="Authority">SQLite WAL ledger; JSON is an export only</Field>
      </dl>
    );
  }

  return (
    <AnimatePresence>
      {selection && (
        <motion.aside
          key="inspector"
          role="complementary"
          aria-label="Inspector"
          initial={{ x: 380, opacity: 0.6 }}
          animate={{ x: 0, opacity: 1 }}
          exit={{ x: 380, opacity: 0 }}
          transition={{ type: 'spring', stiffness: 380, damping: 36 }}
          className="hud-glass absolute right-0 top-0 z-20 flex h-full w-[360px] max-w-full flex-col"
        >
          <header className="flex items-start justify-between border-b border-surface-border px-4 py-3">
            <div className="min-w-0">
              <div className="text-[10px] uppercase tracking-widest text-zinc-500">{subtitle}</div>
              <h3 className="truncate font-mono text-sm font-semibold text-zinc-100">{title}</h3>
            </div>
            <button type="button" onClick={onClose} aria-label="Close inspector" className="rounded-sm p-1 text-zinc-400 hover:bg-surface-2 hover:text-zinc-100">
              <X className="h-4 w-4" />
            </button>
          </header>
          <div className="flex-1 overflow-y-auto px-4 py-3">{body}</div>
          <footer className="flex items-center gap-1.5 border-t border-surface-border px-4 py-2 font-mono text-[10px] text-zinc-500">
            <ShieldCheck className="h-3 w-3" /> Read-only view of coordinator state. Actions call backend operations.
          </footer>
        </motion.aside>
      )}
    </AnimatePresence>
  );
}
