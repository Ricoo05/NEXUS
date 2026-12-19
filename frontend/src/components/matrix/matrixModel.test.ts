import { describe, expect, it } from 'vitest';
import { allProviders, handoff, task } from '../../test/fixtures';
import { CORE_POSITIONS, deriveMatrix, type CoreState } from './matrixModel';

const order = ['claude', 'antigravity', 'codex'] as const;
const NOW = Date.parse('2026-12-19T12:00:30Z');
const base = { order: [...order], handoffs: [], now: NOW };
const states = (providers: ReturnType<typeof allProviders>, tasks = [] as ReturnType<typeof task>[]) =>
  Object.fromEntries(deriveMatrix({ ...base, providers, tasks }).cores.map((c) => [c.id, c.state])) as Record<string, CoreState>;

describe('3D matrix model (WebGL-free)', () => {
  it('marks only the first eligible provider READY and the rest STANDBY', () => {
    expect(states(allProviders())).toEqual({ claude: 'READY', antigravity: 'STANDBY', codex: 'STANDBY' });
  });

  it('moves READY down the chain when the primary hits its quota', () => {
    expect(states(allProviders({ claude: { state: 'quota_exhausted' } }))).toEqual({
      claude: 'QUOTA_HIT',
      antigravity: 'READY',
      codex: 'STANDBY',
    });
  });

  it('shows ACTIVE for a provider with a running task, regardless of rank', () => {
    const s = states(allProviders(), [task('t1', 'codex', 'running', { worktree: 'C:\\w\\codex-backend' })]);
    expect(s.codex).toBe('ACTIVE');
    expect(s.claude).toBe('READY');
  });

  it('never claims READY for a provider that was never verified', () => {
    const s = states(allProviders({ claude: { state: 'unknown', installed: false } }));
    expect(s.claude).toBe('UNKNOWN');
    expect(s.antigravity).toBe('READY');
  });

  it('reports auth, paused and offline honestly', () => {
    expect(states(allProviders({ claude: { state: 'auth_required' } })).claude).toBe('AUTH_REQUIRED');
    expect(states(allProviders({ claude: { paused: true } })).claude).toBe('PAUSED');
    expect(states(allProviders({ claude: { state: 'offline' } })).claude).toBe('OFFLINE');
  });

  it('follows the configured failover order for rank and the bus chain', () => {
    const m = deriveMatrix({ ...base, order: ['codex', 'claude', 'antigravity'], providers: allProviders(), tasks: [] });
    expect(m.cores.map((c) => [c.id, c.rank])).toEqual([['codex', 1], ['claude', 2], ['antigravity', 3]]);
    expect(m.conduits.filter((c) => c.kind === 'bus').map((c) => `${c.from}>${c.to}`)).toEqual(['codex>claude', 'claude>antigravity']);
    expect(m.cores.find((c) => c.id === 'codex')?.state).toBe('READY');
  });

  it('keeps the tactical formation: Claude left, Antigravity centre, Codex right, hub in front', () => {
    const m = deriveMatrix({ ...base, providers: allProviders(), tasks: [] });
    expect(CORE_POSITIONS.claude[0]).toBeLessThan(CORE_POSITIONS.antigravity[0]);
    expect(CORE_POSITIONS.antigravity[0]).toBeLessThan(CORE_POSITIONS.codex[0]);
    expect(m.hubPosition[2]).toBeGreaterThan(CORE_POSITIONS.claude[2]);
  });

  it('lights the dispatch conduit only for an executing provider', () => {
    const m = deriveMatrix({ ...base, providers: allProviders(), tasks: [task('t1', 'claude', 'leased')] });
    const live = m.conduits.filter((c) => c.kind === 'dispatch' && c.live).map((c) => c.to);
    expect(live).toEqual(['claude']);
  });

  it('reroutes the failover bus with a handoff pulse after a recent handoff, then settles', () => {
    const recent = handoff('claude', 'antigravity', '2026-12-19T12:00:10Z');
    const m = deriveMatrix({ ...base, providers: allProviders(), tasks: [], handoffs: [recent] });
    const bus = m.conduits.find((c) => c.id === 'bus-claude>antigravity');
    expect(bus).toMatchObject({ kind: 'handoff', live: true });
    const old = deriveMatrix({ ...base, now: NOW + 10 * 60_000, providers: allProviders(), tasks: [], handoffs: [recent] });
    expect(old.conduits.find((c) => c.id === 'bus-claude>antigravity')).toMatchObject({ kind: 'bus', live: false });
  });

  it('draws a direct conduit for a handoff between non-adjacent cores (claude -> codex)', () => {
    const m = deriveMatrix({ ...base, providers: allProviders(), tasks: [], handoffs: [handoff('claude', 'codex', '2026-12-19T12:00:20Z')] });
    expect(m.conduits.find((c) => c.id === 'handoff-claude>codex')).toMatchObject({ kind: 'handoff', live: true });
  });

  it('scopes telemetry to the selected project', () => {
    const tasks = [task('a', 'claude', 'running', { project_id: 'finos-core' }), task('b', 'codex', 'running', { project_id: 'omnis-ray' })];
    const scoped = deriveMatrix({ ...base, providers: allProviders(), tasks, projectId: 'omnis-ray' });
    expect(scoped.cores.find((c) => c.id === 'claude')?.running).toBe(0);
    expect(scoped.cores.find((c) => c.id === 'codex')?.running).toBe(1);
    const all = deriveMatrix({ ...base, providers: allProviders(), tasks, projectId: 'all-projects' });
    expect(all.cores.reduce((n, c) => n + c.running, 0)).toBe(2);
  });
});
