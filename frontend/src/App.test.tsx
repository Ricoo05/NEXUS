import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';

class MockEventSource {
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener() {}
  close() {}
}

describe('NEXUS Command Center', () => {
  beforeEach(() => {
    vi.stubGlobal('EventSource', MockEventSource);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.includes('/api/v1/status')) {
          return new Response(
            JSON.stringify({
              schema_version: 1,
              service: 'nexus',
              timestamp_utc: '2026-12-19T12:00:00Z',
              source: 'live',
              dispatch_ready: false,
              dispatch_reason: 'isolation_unavailable',
              paid_api_fallback: false,
              pause_all: false,
              emergency_stop: false,
              pending_approvals: 0,
              task_counts: { total: 0, done: 0, running: 0, queued: 0, blocked: 0 },
              providers: [
                { id: 'claude', state: 'unknown', installed: true, authentication: 'unknown', version: 'unknown', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
                { id: 'codex', state: 'unknown', installed: true, authentication: 'unknown', version: 'unknown', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
                { id: 'antigravity', state: 'unknown', installed: true, authentication: 'unknown', version: 'unknown', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
              ],
            }),
            { status: 200 }
          );
        }
        return new Response(JSON.stringify({ tasks: [], projects: [], events: [], reviews: [], items: [], approvals: [], entries: [], settings: { routing_mode: 'autonomous', auto_failover: true, quota_warning_pct: 20, quota_critical_pct: 10, max_workers_per_provider: 1, retry_limit: 2, cooldown_seconds: 60, deadline_seconds: 900, review_policy: 'cross_provider', paid_api_fallback: false, pause_all: false, emergency_stop: false }, routing_modes: ['autonomous', 'balanced'], providers: [], roles: [], handoffs: [], checkpoints: [], auto_failover: true, quota_warning_pct: 20, quota_critical_pct: 10, cooldown_seconds: 60, retry_limit: 2, available: false, reason: 'none', total_tasks: 0, by_provider: {}, by_status: {}, total_duration_ms: 0, total_retries: 0, total_failovers: 0, note: '' }), { status: 200 });
      })
    );
  });

  it('renders fail-closed status and paid API fallback OFF', async () => {
    render(<App />);
    expect(await screen.findByText(/FAIL-CLOSED: isolation_unavailable/i)).toBeTruthy();
    expect(screen.getByText('NEXUS')).toBeTruthy();
    expect(screen.getByText('OFF')).toBeTruthy();
  });

  it('navigates to Provider Ops showing UNKNOWN quotas and Failover & Roles', async () => {
    render(<App />);
    await screen.findByText(/FAIL-CLOSED: isolation_unavailable/i);
    fireEvent.click(screen.getByRole('button', { name: /Provider Ops/i }));
    expect(await screen.findByText('RUN CLI DISCOVERY')).toBeTruthy();
    expect(screen.getAllByText('UNKNOWN').length).toBeGreaterThanOrEqual(2);
    fireEvent.click(screen.getByRole('button', { name: /Failover & Roles/i }));
    expect(await screen.findByText(/Dynamic Role Assignments/i)).toBeTruthy();
    expect(screen.getByText(/ENABLED/i)).toBeTruthy();
  });
});
