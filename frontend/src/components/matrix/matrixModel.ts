import { isEligible } from '../../providers';
import type { HandoffRecord, ProviderId, ProviderStatus, TaskRecord } from '../../types';

/** Honest per-core state. Nothing is "READY" unless the backend says the provider can take work. */
export type CoreState = 'ACTIVE' | 'READY' | 'STANDBY' | 'QUOTA_HIT' | 'AUTH_REQUIRED' | 'PAUSED' | 'OFFLINE' | 'UNKNOWN';

export interface CoreModel {
  id: ProviderId;
  state: CoreState;
  /** 1-based position in the failover chain. */
  rank: number;
  running: number;
  queued: number;
  activeTaskId: string | null;
  worktree: string | null;
  position: [number, number, number];
}

export type ConduitKind = 'dispatch' | 'bus' | 'handoff';

export interface ConduitModel {
  id: string;
  from: ProviderId | 'hub';
  to: ProviderId | 'hub';
  kind: ConduitKind;
  /** Energy is flowing along this path right now. */
  live: boolean;
}

export interface MatrixModel {
  cores: CoreModel[];
  conduits: ConduitModel[];
  hubPosition: [number, number, number];
}

/** Tactical formation: Claude left, Antigravity centre (set back), Codex right; the hub sits in the foreground. */
export const CORE_POSITIONS: Record<ProviderId, [number, number, number]> = {
  claude: [-6.5, 0, -1.5],
  antigravity: [0, 0, -4],
  codex: [6.5, 0, -1.5],
};
export const HUB_POSITION: [number, number, number] = [0, 0, 3.2];
export const HANDOFF_PULSE_MS = 90_000;

const RUNNING = new Set(['running', 'leased']);
const QUEUED = new Set(['planned', 'ready']);

export function coreState(p: ProviderStatus | undefined, running: number, primary: boolean): CoreState {
  if (!p) return 'UNKNOWN';
  if (p.paused) return 'PAUSED';
  if (p.state === 'quota_exhausted' || p.state === 'rate_limited') return 'QUOTA_HIT';
  if (p.state === 'auth_required' || p.state === 'permission_blocked') return 'AUTH_REQUIRED';
  if (p.state === 'offline') return 'OFFLINE';
  if (!p.installed && p.state === 'unknown') return 'UNKNOWN';
  if (running > 0) return 'ACTIVE';
  if (!isEligible(p)) return 'OFFLINE';
  return primary ? 'READY' : 'STANDBY';
}

export function deriveMatrix(input: {
  providers: ProviderStatus[];
  tasks: TaskRecord[];
  order: ProviderId[];
  handoffs: HandoffRecord[];
  now: number;
  /** Optional project scope: only tasks of this project drive the telemetry. */
  projectId?: string | null;
}): MatrixModel {
  const { providers, order, handoffs, now } = input;
  const tasks = input.projectId && input.projectId !== 'all-projects' ? input.tasks.filter((t) => t.project_id === input.projectId) : input.tasks;
  const firstEligible = order.find((id) => {
    const p = providers.find((x) => x.id === id);
    return p ? isEligible(p) : false;
  });

  const cores: CoreModel[] = order.map((id, idx) => {
    const p = providers.find((x) => x.id === id);
    const mine = tasks.filter((t) => t.provider === id);
    const running = mine.filter((t) => RUNNING.has(t.status));
    const queued = mine.filter((t) => QUEUED.has(t.status)).length;
    const active = running[0] ?? null;
    return {
      id,
      state: coreState(p, running.length, id === firstEligible),
      rank: idx + 1,
      running: running.length,
      queued,
      activeTaskId: active?.id ?? null,
      worktree: active?.worktree ?? null,
      position: CORE_POSITIONS[id],
    };
  });

  const conduits: ConduitModel[] = cores.map((c) => ({
    id: `dispatch-${c.id}`,
    from: 'hub',
    to: c.id,
    kind: 'dispatch',
    live: c.state === 'ACTIVE',
  }));

  const recent = handoffs
    .filter((h) => h.new_provider && now - Date.parse(h.created_at) <= HANDOFF_PULSE_MS)
    .map((h) => ({ from: h.previous_provider as ProviderId, to: h.new_provider as ProviderId }));
  const busPairs: Array<[ProviderId, ProviderId]> = order.slice(1).map((id, i) => [order[i], id]);
  const seen = new Set<string>();
  for (const [a, b] of busPairs) {
    const key = `${a}>${b}`;
    seen.add(key);
    const hit = recent.some((r) => (r.from === a && r.to === b) || (r.from === b && r.to === a));
    conduits.push({ id: `bus-${key}`, from: a, to: b, kind: hit ? 'handoff' : 'bus', live: hit });
  }
  for (const r of recent) {
    const key = `${r.from}>${r.to}`;
    const rev = `${r.to}>${r.from}`;
    if (seen.has(key) || seen.has(rev) || r.from === r.to) continue;
    seen.add(key);
    conduits.push({ id: `handoff-${key}`, from: r.from, to: r.to, kind: 'handoff', live: true });
  }
  return { cores, conduits, hubPosition: HUB_POSITION };
}

export const CORE_STATE_STYLE: Record<CoreState, { label: string; tone: 'live' | 'ok' | 'idle' | 'warn' | 'bad' | 'unknown' }> = {
  ACTIVE: { label: 'ACTIVE', tone: 'live' },
  READY: { label: 'READY', tone: 'ok' },
  STANDBY: { label: 'STANDBY', tone: 'idle' },
  QUOTA_HIT: { label: 'QUOTA_HIT', tone: 'bad' },
  AUTH_REQUIRED: { label: 'AUTH_REQUIRED', tone: 'warn' },
  PAUSED: { label: 'PAUSED', tone: 'warn' },
  OFFLINE: { label: 'OFFLINE', tone: 'bad' },
  UNKNOWN: { label: 'UNKNOWN', tone: 'unknown' },
};
