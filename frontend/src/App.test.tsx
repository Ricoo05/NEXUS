import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './App';
import { authFetch, getAuthHeaders, setAuthHeadersProvider } from './auth';

vi.mock('@tauri-apps/api/core', () => ({
  invoke: vi.fn(async (cmd: string) =>
    cmd === 'get_api_token_header' ? 'Bearer tauri-ipc-token-0123456789abcdef0123' : null
  ),
}));

class MockEventSource {
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  addEventListener() {}
  close() {}
}

describe('NEXUS V2 Codex-style Desktop UI', () => {
  beforeEach(() => {
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    });
    Element.prototype.scrollIntoView = vi.fn();
    vi.stubGlobal('EventSource', MockEventSource);
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = String(url);
        if (u.includes('/api/models') || u.includes('/api/threads')) {
          return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 });
        }
        if (u.includes('/api/v1/plans/submit') && init?.method === 'POST') {
          return new Response(
            JSON.stringify({
              dispatch_ready: false,
              dispatch_reason: 'isolation_unavailable',
              tasks: [
                { id: 'demo-claude', project_id: 'default', provider: 'claude', objective: 'Architect API contract', status: 'planned', dependencies: [], priority: 50, allowed_paths: ['nexus/'], excluded_paths: [], base_sha: null, branch: null, worktree: null, retries: 0, max_retries: 2, routing_reason: 'test', verification_status: 'pending', duration_ms: 0, failover_count: 0, updated_at: '', created_at: '' },
                { id: 'demo-agy', project_id: 'default', provider: 'antigravity', objective: 'Build UI view', status: 'planned', dependencies: [], priority: 50, allowed_paths: ['frontend/'], excluded_paths: [], base_sha: null, branch: null, worktree: null, retries: 0, max_retries: 2, routing_reason: 'test', verification_status: 'pending', duration_ms: 0, failover_count: 0, updated_at: '', created_at: '' },
                { id: 'demo-codex', project_id: 'default', provider: 'codex', objective: 'Write tests', status: 'planned', dependencies: [], priority: 50, allowed_paths: ['tests/'], excluded_paths: [], base_sha: null, branch: null, worktree: null, retries: 0, max_retries: 2, routing_reason: 'test', verification_status: 'pending', duration_ms: 0, failover_count: 0, updated_at: '', created_at: '' },
              ],
            }),
            { status: 200 }
          );
        }
        if (u.includes('/api/projects')) {
          return new Response(
            JSON.stringify({
              projects: [
                {
                  project_id: 'nexus',
                  name: 'NEXUS',
                  root_path: 'C:\\Projects\\NEXUS',
                  origin_source: 'codex',
                  git_branch: 'nexus/v2/codex-ui',
                  git_remote: null,
                  is_dirty: false,
                  detected_stack: ['React', 'Python'],
                  summary: 'Cross-provider orchestrator',
                  worktrees: [],
                  last_modified: null,
                  last_active_provider: 'claude',
                  recent_tasks: [],
                  is_self: true,
                  markers: [],
                },
              ],
              total: 1,
              roots: [],
              last_scanned_at: '2026-12-19T16:00:00Z',
            }),
            { status: 200 }
          );
        }
        if (u.includes('/api/v1/status')) {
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
                { id: 'claude', state: 'available', installed: true, authentication: 'signed_in', version: '2.1.353', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
                { id: 'antigravity', state: 'available', installed: true, authentication: 'signed_in', version: '1.6.1', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
                { id: 'codex', state: 'available', installed: true, authentication: 'signed_in', version: '0.167.0', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
              ],
            }),
            { status: 200 }
          );
        }
        return new Response(
          JSON.stringify({
            tasks: [],
            events: [],
            reviews: [],
            items: [],
            approvals: [],
            entries: [],
            reports: {},
            settings: { routing_mode: 'autonomous', auto_failover: true, max_workers_per_provider: 1, retry_limit: 2, cooldown_seconds: 60, deadline_seconds: 900, review_policy: 'cross_provider', paid_api_fallback: false, pause_all: false, emergency_stop: false, provider_order: ['claude', 'antigravity', 'codex'] },
            effective_provider_order: ['claude', 'antigravity', 'codex'],
            routing_modes: ['autonomous', 'failover_chain'],
            providers: [
              { id: 'claude', state: 'available', installed: true, authentication: 'signed_in', version: '2.1.353', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
              { id: 'antigravity', state: 'available', installed: true, authentication: 'signed_in', version: '1.6.1', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
              { id: 'codex', state: 'available', installed: true, authentication: 'signed_in', version: '0.167.0', quota: 'unknown', billing: 'unknown', paused: false, cooldown_until: null, last_error: null, last_checked_at: null },
            ],
            roles: [],
            handoffs: [],
            checkpoints: [],
            auto_failover: true,
          }),
          { status: 200 }
        );
      })
    );
  });

  it('renders clean sidebar, empty thread canvas, and right drawer closed by default', async () => {
    render(<App />);
    expect(await screen.findByText('What should we build next?')).toBeTruthy();
    expect(screen.getByRole('button', { name: /New Thread/i })).toBeTruthy();
    expect(screen.getAllByText('NEXUS').length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByLabelText('System and failover drawer')).toBeNull();
  });

  it('opens Model & Effort popover with all presets, models, and effort levels', async () => {
    render(<App />);
    await screen.findByText('What should we build next?');
    fireEvent.click(screen.getByRole('button', { name: /Balanced/i }));
    expect(screen.getByRole('button', { name: 'Fast' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Max Intelligence' })).toBeTruthy();
    expect(screen.getByText(/Opus 5.5/i)).toBeTruthy();
    expect(screen.getByText(/GPT-6.3 Astra/i)).toBeTruthy();
    expect(screen.getByText(/Gemini Helium \(Medium\)/i)).toBeTruthy();
    expect(screen.getByLabelText('Enable Codex')).toBeTruthy();
    expect(screen.getByLabelText('Claude effort')).toBeTruthy();
  });

  it('opens Right Drawer from bottom status pill showing honest UNKNOWN quotas', async () => {
    render(<App />);
    await screen.findByText('What should we build next?');
    fireEvent.click(screen.getByRole('button', { name: /Open system and failover status/i }));
    expect(await screen.findByText('Failover Priority')).toBeTruthy();
    expect(screen.getAllByText('UNKNOWN').length).toBeGreaterThanOrEqual(3);
  });

  it('submits a prompt and renders unified response with collapsible Compare accordion', async () => {
    render(<App />);
    await screen.findByText('What should we build next?');
    const box = screen.getByPlaceholderText(/Ask Claude, Antigravity, and Codex/i);
    fireEvent.change(box, { target: { value: 'Build auth check' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send prompt' }));
    expect(await screen.findByText(/Planned on Live Coordinator/i)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Compare Claude · Antigravity · Codex/i })).toBeTruthy();
  });

  it('allows selecting Auto mode and renders routing, consensus, and straggler cut badges calmly', async () => {
    render(<App />);
    await screen.findByText('What should we build next?');
    fireEvent.click(screen.getByRole('button', { name: 'Combined' }));
    const autoBtn = screen.getByRole('button', { name: /Adaptive \(Auto\)/i });
    expect(autoBtn).toBeTruthy();
    fireEvent.click(autoBtn);
    expect(screen.getByRole('button', { name: 'Auto' })).toBeTruthy();

    const { ThreadCanvas } = await import('./components/ThreadCanvas');
    const { DEFAULT_MODELS } = await import('./models');
    render(
      <ThreadCanvas
        messages={[
          {
            id: 'msg_auto_1',
            role: 'assistant',
            content: 'Unified consensus answer.',
            createdAt: '2026-12-20T00:00:00Z',
            mode: 'council',
            routing: {
              requested: 'auto',
              resolved: 'council',
              reason: 'complex request benefits from synthesis',
              effort_adjustments: { claude: 'high' },
            },
            consensus: { score: 0.72, level: 'high', outliers: ['codex'] },
            contributions: [
              { provider: 'claude', model: 'sonnet', effort: 'high', status: 'done', content: 'Claude view.' },
              { provider: 'antigravity', model: 'gemini-helium-medium', effort: 'medium', status: 'done', content: 'AGY view.' },
              { provider: 'codex', model: 'gpt-6.2-sol', effort: 'medium', status: 'skipped', errorCode: 'straggler_cut', content: '' },
            ],
          },
        ]}
        catalog={DEFAULT_MODELS}
        activeProjectName="NEXUS"
        onUseStarter={() => {}}
        onOpenDiffInDrawer={() => {}}
      />
    );
    expect(screen.getByText('council')).toBeTruthy();
    expect(screen.getByText('complex request benefits from synthesis')).toBeTruthy();
    expect(screen.getByText(/effort: Claude=high/i)).toBeTruthy();
    expect(screen.getByText(/consensus: high \(0\.72\)/i)).toBeTruthy();
    expect(screen.getByText(/outlier: Codex/i)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Compare Claude · Antigravity · Codex/i }));
    expect(screen.getByText('Cut to save time.')).toBeTruthy();
    expect(screen.queryByText('straggler_cut')).toBeNull();
  });

  it('renders provisional_answer draft then replaces cleanly on synthesis_done, and renders hedge notes neutrally', async () => {
    const encoder = new TextEncoder();
    const ssePayload = [
      'event: message_started\ndata: {"id":"msg-sse-1","routing":{"requested":"auto","resolved":"council","reason":"parallel synthesis"}}\n\n',
      'event: agent_started\ndata: {"provider":"claude","model":"sonnet","effort":"low"}\n\n',
      'event: agent_done\ndata: {"provider":"claude","status":"ok","text":"Provisional answer from Claude."}\n\n',
      'event: provisional_answer\ndata: {"provider":"claude","text":"Provisional answer from Claude.","basis":["claude"]}\n\n',
    ];
    let releaseSecondChunk!: () => void;
    const secondChunkGate = new Promise<void>((res) => {
      releaseSecondChunk = res;
    });
    const stream = new ReadableStream<Uint8Array>({
      async start(controller) {
        controller.enqueue(encoder.encode(ssePayload.join('')));
        await secondChunkGate;
        controller.enqueue(
          encoder.encode(
            'event: synthesis_done\ndata: {"provider":"antigravity","text":"Final synthesized response.","basis":["claude","antigravity"]}\n\n' +
              'event: message_done\ndata: {"message":{"id":"msg-sse-1","mode":"auto","routing":{"requested":"auto","resolved":"council","reason":"parallel synthesis"},"agents":{"claude":{"model":"sonnet","effort":"low","status":"ok","text":"Provisional answer from Claude."}},"synthesis":{"text":"Final synthesized response.","basis":["claude","antigravity"]}}}\n\n'
          )
        );
        controller.close();
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(stream, { status: 200, headers: { 'Content-Type': 'text/event-stream' } }))
    );

    const { consumeContractSse } = await import('./v2Api');
    const { ThreadCanvas } = await import('./components/ThreadCanvas');
    const { DEFAULT_MODELS } = await import('./models');
    const updates: import('./v2Types').ThreadMessage[] = [];
    const initialMsg: import('./v2Types').ThreadMessage = {
      id: 'msg-sse-1',
      role: 'assistant',
      content: '',
      createdAt: '2026-12-20T00:00:00Z',
      mode: 'auto',
      streaming: true,
    };
    const ssePromise = consumeContractSse('/api/threads/thr-1/stream', initialMsg, {
      onAssistantUpdate: (m: import('./v2Types').ThreadMessage) => updates.push(m),
    });

    await vi.waitFor(() => {
      expect(updates.some((u) => u.provisional && u.content === 'Provisional answer from Claude.')).toBe(true);
    });
    const draftMsg = updates.find((u) => u.provisional)!;
    const { rerender } = render(
      <ThreadCanvas
        messages={[draftMsg]}
        catalog={DEFAULT_MODELS}
        activeProjectName="NEXUS"
        onUseStarter={() => {}}
        onOpenDiffInDrawer={() => {}}
      />
    );
    expect(screen.getByText('Draft, refining...')).toBeTruthy();
    expect(screen.getByText('Provisional answer from Claude.')).toBeTruthy();

    releaseSecondChunk();
    const finalMsg = await ssePromise;
    expect(finalMsg.provisional).toBe(false);
    expect(finalMsg.content).toBe('Final synthesized response.');
    rerender(
      <ThreadCanvas
        messages={[
          finalMsg,
          {
            id: 'msg_hedge_1',
            role: 'assistant',
            content: 'Hedged winner response.',
            createdAt: '2026-12-20T00:00:00Z',
            mode: 'failover',
            hedged: true,
            hedge: { from: 'claude', to: 'antigravity', afterMs: 8000 },
            routing: { requested: 'auto', resolved: 'failover', reason: 'simple lookup' },
            contributions: [
              { provider: 'antigravity', model: 'gemini-helium-low', effort: 'low', status: 'done', content: 'Fast reply.' },
              { provider: 'claude', model: 'opus', effort: 'max', status: 'skipped', errorCode: 'hedge_lost', content: '' },
            ],
          },
        ]}
        catalog={DEFAULT_MODELS}
        activeProjectName="NEXUS"
        onUseStarter={() => {}}
        onOpenDiffInDrawer={() => {}}
      />
    );
    expect(screen.queryByText('Draft, refining...')).toBeNull();
    expect(screen.queryByText('Provisional answer from Claude.')).toBeNull();
    expect(screen.getByText('Final synthesized response.')).toBeTruthy();
    expect(screen.getByText('backup started after 8s')).toBeTruthy();
    expect(screen.getByText('hedged')).toBeTruthy();
    expect(screen.getByText('cut to save time')).toBeTruthy();
    expect(screen.queryByText('hedge_lost')).toBeNull();
  });

  it('handles fresh-chat-per-topic settings toggle, debounced topic-check hint, keep_context, and message topic chip', async () => {
    const calls: Array<{ url: string; method: string; body?: Record<string, unknown> }> = [];
    let topicShiftReturn = true;
    const encoder = new TextEncoder();

    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = String(url);
        const method = (init?.method ?? 'GET').toUpperCase();
        let parsedBody: Record<string, unknown> | undefined;
        if (typeof init?.body === 'string') {
          try {
            parsedBody = JSON.parse(init.body) as Record<string, unknown>;
          } catch {
            // ignore
          }
        }
        calls.push({ url: u, method, body: parsedBody });

        if (u.endsWith('/api/v1/settings') && method === 'GET') {
          return new Response(
            JSON.stringify({
              settings: {
                routing_mode: 'autonomous',
                auto_failover: true,
                fresh_chat_per_topic: true,
                max_workers_per_provider: 1,
                retry_limit: 2,
                cooldown_seconds: 60,
                deadline_seconds: 900,
                review_policy: 'cross_provider',
                paid_api_fallback: false,
                pause_all: false,
                emergency_stop: false,
                provider_order: ['claude', 'antigravity', 'codex'],
              },
              effective_provider_order: ['claude', 'antigravity', 'codex'],
              routing_modes: ['autonomous', 'failover_chain'],
            }),
            { status: 200 }
          );
        }
        if (u.endsWith('/api/v1/settings') && method === 'PUT') {
          return new Response(JSON.stringify({ schema_version: 1, settings: parsedBody ?? {} }), { status: 200 });
        }
        if (u.includes('/api/models')) {
          return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 });
        }
        if (u.includes('/api/threads?') || u.endsWith('/api/threads')) {
          if (method === 'POST') {
            return new Response(
              JSON.stringify({
                id: 'thr_fresh_new',
                project_id: parsedBody?.project_id ?? 'nexus',
                title: parsedBody?.title ?? 'New thread',
                last_mode: 'council',
                created_at: '2026-12-20T00:01:00Z',
                updated_at: '2026-12-20T00:01:00Z',
                message_count: 0,
              }),
              { status: 201 }
            );
          }
          return new Response(
            JSON.stringify({
              threads: [
                {
                  id: 'thr_existing',
                  project_id: 'nexus',
                  title: 'SQLite WAL comparison',
                  last_mode: 'council',
                  created_at: '2026-12-20T00:00:00Z',
                  updated_at: '2026-12-20T00:00:00Z',
                  message_count: 1,
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (u.endsWith('/api/threads/thr_existing')) {
          return new Response(
            JSON.stringify({
              id: 'thr_existing',
              project_id: 'nexus',
              title: 'SQLite WAL comparison',
              messages: [
                {
                  id: 'm1',
                  prompt: 'Compare SQLite WAL vs Postgres',
                  mode: 'council',
                  created_at: '2026-12-20T00:00:00Z',
                  status: 'done',
                  topic: { shift: true, score: 0.01, reason: 'no overlap', fresh_context: true },
                  agents: {
                    claude: { model: 'sonnet', effort: 'medium', status: 'ok', text: 'SQLite WAL answer.' },
                  },
                  synthesis: { text: 'Stay on SQLite WAL.', basis: ['claude'] },
                },
              ],
            }),
            { status: 200 }
          );
        }
        if (u.endsWith('/api/threads/thr_existing/topic-check')) {
          return new Response(
            JSON.stringify({
              shift: topicShiftReturn,
              score: topicShiftReturn ? 0.01 : 0.65,
              reason: topicShiftReturn ? 'no overlap with recent conversation' : 'related to the recent conversation',
              enabled: true,
              project_id: 'nexus',
            }),
            { status: 200 }
          );
        }
        if (u.endsWith('/api/threads/thr_existing/messages') && method === 'POST') {
          return new Response(
            JSON.stringify({
              message_id: 'm2',
              stream_url: '/api/threads/thr_existing/stream?message_id=m2',
              status: 'queued',
            }),
            { status: 202 }
          );
        }
        if (u.includes('/api/threads/thr_existing/stream')) {
          const sse = new ReadableStream<Uint8Array>({
            start(controller) {
              controller.enqueue(
                encoder.encode(
                  'event: message_done\ndata: {"message":{"id":"m2","prompt":"Prompt kept here","mode":"council","created_at":"2026-12-20T00:02:00Z","status":"done","agents":{},"synthesis":{"text":"Kept in thread answer.","basis":["claude"]}}}\n\n'
                )
              );
              controller.close();
            },
          });
          return new Response(sse, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
        }
        if (u.includes('/api/projects')) {
          return new Response(JSON.stringify({ projects: [], total: 0, roots: [], last_scanned_at: '' }), { status: 200 });
        }
        if (u.includes('/api/v1/status')) {
          return new Response(
            JSON.stringify({
              schema_version: 1,
              service: 'nexus',
              timestamp_utc: '',
              source: 'live',
              dispatch_ready: true,
              dispatch_reason: 'ready',
              paid_api_fallback: false,
              pause_all: false,
              emergency_stop: false,
              pending_approvals: 0,
              task_counts: { total: 0, done: 0, running: 0, queued: 0, blocked: 0 },
              providers: [],
            }),
            { status: 200 }
          );
        }
        return new Response(
          JSON.stringify({
            events: [],
            providers: [],
            auto_failover: true,
            roles: [],
            handoffs: [],
            checkpoints: [],
          }),
          { status: 200 }
        );
      })
    );

    render(<App />);
    // Wait for initial mount fetches (threads, settings, status, exam catalog) to settle cleanly
    expect(await screen.findByText('New topic - fresh context')).toBeTruthy();
    await vi.waitFor(() => {
      expect(calls.some((c) => c.url.endsWith('/api/v1/settings'))).toBe(true);
      expect(calls.some((c) => c.url.includes('/api/exams/catalog'))).toBe(true);
    });
    expect(screen.getByRole('button', { name: 'Move to new thread' })).toBeTruthy();

    const box = screen.getByPlaceholderText(/Ask Claude, Antigravity, and Codex/i) as HTMLTextAreaElement;

    // Case 1: follow-up (shift=false) -> no hint
    topicShiftReturn = false;
    await act(async () => {
      fireEvent.change(box, { target: { value: 'Tell me more about that SQLite checkpoint behavior' } });
      await new Promise((r) => setTimeout(r, 450));
    });
    expect(calls.some((c) => c.url.includes('/topic-check'))).toBe(true);
    expect(screen.queryByText(/New topic - start a fresh thread\?/i)).toBeNull();

    // Case 2: new topic (shift=true) -> hint appears, Keep here -> keep_context: true sent
    topicShiftReturn = true;
    await act(async () => {
      fireEvent.change(box, { target: { value: 'Build a Kubernetes HPA manifest targeting CPU load' } });
      await new Promise((r) => setTimeout(r, 450));
    });
    expect(screen.getByText(/New topic - start a fresh thread\?/i)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Keep here' }));
    });
    expect(screen.queryByText(/New topic - start a fresh thread\?/i)).toBeNull();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send prompt' }));
      await new Promise((r) => setTimeout(r, 30));
    });
    const postMsg = calls.find((c) => c.url.endsWith('/api/threads/thr_existing/messages') && c.method === 'POST');
    expect(postMsg?.body?.keep_context).toBe(true);
    expect(screen.getByText('Kept in thread answer.')).toBeTruthy();

    // Case 3: New thread button creates a thread in same project and moves typed prompt there
    await act(async () => {
      fireEvent.change(box, { target: { value: 'Design a Stripe billing webhook retry queue handler' } });
      await new Promise((r) => setTimeout(r, 450));
    });
    expect(screen.getByText(/New topic - start a fresh thread\?/i)).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'New thread' }));
      await new Promise((r) => setTimeout(r, 30));
    });
    const createCall = calls.find((c) => c.url.endsWith('/api/threads') && c.method === 'POST');
    expect(createCall?.body?.project_id).toBe('nexus');
    expect(box.value).toBe('Design a Stripe billing webhook retry queue handler');

    // Case 4: Settings toggle calls PUT /api/v1/settings with fresh_chat_per_topic: false
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Open system and failover status/i }));
    });
    const toggle = screen.getByRole('switch', { name: 'Fresh chat per topic' });
    await act(async () => {
      fireEvent.click(toggle);
      await new Promise((r) => setTimeout(r, 30));
    });
    const putSettings = calls.find((c) => c.url.endsWith('/api/v1/settings') && c.method === 'PUT');
    expect(putSettings?.body?.fresh_chat_per_topic).toBe(false);
  });

  it('clearly displays all three providers contributing to one unified intelligence', async () => {
    const { ThreadCanvas } = await import('./components/ThreadCanvas');
    const { DEFAULT_MODELS } = await import('./models');
    render(
      <ThreadCanvas
        messages={[
          {
            id: 'msg_unified_3',
            role: 'assistant',
            content: 'Unified three-provider synthesis answer.',
            createdAt: '2026-12-20T00:00:00Z',
            mode: 'council',
            synthesisBasis: ['claude', 'antigravity', 'codex'],
            synthesizer: 'codex',
            contributions: [
              { provider: 'claude', model: 'sonnet', effort: 'medium', status: 'done', content: 'Claude view.' },
              { provider: 'antigravity', model: 'gemini-helium-medium', effort: 'medium', status: 'done', content: 'Antigravity view.' },
              { provider: 'codex', model: 'gpt-6.2-sol', effort: 'medium', status: 'done', content: 'Codex view.' },
            ],
          },
        ]}
        catalog={DEFAULT_MODELS}
        activeProjectName="NEXUS"
        onUseStarter={() => {}}
        onOpenDiffInDrawer={() => {}}
      />
    );
    expect(screen.getByText('unified from')).toBeTruthy();
    expect(screen.getByRole('button', { name: /Compare Claude · Antigravity · Codex/i })).toBeTruthy();
    expect(screen.getByText('Unified three-provider synthesis answer.')).toBeTruthy();
  });

  it('renders GFM Markdown tables cleanly without breaking inline pipe prose', async () => {
    const { MarkdownView } = await import('./components/MarkdownView');
    const md = [
      'Comparison summary:',
      '| Dimension | SQLite (WAL) | Postgres |',
      '| :--- | :---: | ---: |',
      '| **Concurrency** | `BEGIN IMMEDIATE` \\| queued | Multi-writer MVCC |',
      '| Setup | Zero external daemon | Needs [server](https://example.com) |',
      '',
      'Inline prose with A | B stays a paragraph.',
    ].join('\n');
    const { container } = render(<MarkdownView content={md} />);
    const table = container.querySelector('table');
    expect(table).toBeTruthy();
    const headers = Array.from(container.querySelectorAll('thead th')).map((el) => el.textContent);
    expect(headers).toEqual(['Dimension', 'SQLite (WAL)', 'Postgres']);
    const cells = Array.from(container.querySelectorAll('tbody td'));
    expect(cells.map((el) => el.textContent)).toEqual([
      'Concurrency',
      'BEGIN IMMEDIATE | queued',
      'Multi-writer MVCC',
      'Setup',
      'Zero external daemon',
      'Needs server',
    ]);
    expect((container.querySelectorAll('thead th')[1] as HTMLElement).style.textAlign).toBe('center');
    expect((container.querySelectorAll('thead th')[2] as HTMLElement).style.textAlign).toBe('right');
    expect(container.querySelectorAll('p').length).toBe(2);
    expect(screen.getByText('Inline prose with A | B stays a paragraph.')).toBeTruthy();
  });

  it('shows optional GATE link to /exams/ in new window only when /api/exams/catalog reports available', async () => {
    let examAvailable = false;
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const u = String(url);
        if (u.includes('/api/exams/catalog')) {
          return new Response(JSON.stringify({ available: examAvailable }), { status: 200 });
        }
        if (u.includes('/api/models') || u.includes('/api/threads')) {
          return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 });
        }
        if (u.includes('/api/projects')) {
          return new Response(
            JSON.stringify({
              projects: [
                { project_id: 'nexus', name: 'NEXUS', root_path: 'C:\\Projects\\NEXUS', origin_source: 'codex', detected_stack: [], summary: '', worktrees: [], is_self: true, markers: [] },
              ],
              total: 1,
              roots: [],
              last_scanned_at: '',
            }),
            { status: 200 }
          );
        }
        return new Response(JSON.stringify({ providers: [], events: [], settings: {}, roles: [], handoffs: [], checkpoints: [] }), { status: 200 });
      })
    );

    const { unmount } = render(<App />);
    await screen.findByText('What should we build next?');
    expect(screen.queryByRole('link', { name: /GATE/i })).toBeNull();

    unmount();
    examAvailable = true;
    render(<App />);
    const link = await screen.findByRole('link', { name: /GATE/i });
    expect(link.getAttribute('href')).toBe('/exams/');
    expect(link.getAttribute('target')).toBe('_blank');
    expect(link.getAttribute('rel')).toContain('noopener');
  });

  it('enforces local API token sign-in on 401/auth_required, clears input, stores no token in localStorage, and retries on login', async () => {
    let authed = false;
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => store.clear(),
    });
    const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url);
      if (u.includes('/api/auth/status')) {
        return new Response(JSON.stringify({ auth_required: true, authenticated: authed }), { status: 200 });
      }
      if (u.includes('/api/auth/login') && init?.method === 'POST') {
        const parsed = JSON.parse(String(init.body ?? '{}')) as { token?: string };
        if (parsed.token === 'valid-local-token-32chars-minimum!') {
          authed = true;
          return new Response(JSON.stringify({ authenticated: true }), { status: 200 });
        }
        return new Response(JSON.stringify({ detail: 'invalid token' }), { status: 401 });
      }
      if (u.includes('/api/auth/logout') && init?.method === 'POST') {
        authed = false;
        return new Response(JSON.stringify({ authenticated: false }), { status: 200 });
      }
      if (!authed) {
        return new Response(JSON.stringify({ error: 'auth_required' }), { status: 401 });
      }
      if (u.includes('/api/models') || u.includes('/api/threads')) {
        return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 });
      }
      if (u.includes('/api/projects')) {
        return new Response(
          JSON.stringify({
            projects: [
              { project_id: 'nexus-auth-ok', name: 'Protected Repo', root_path: 'C:\\Projects\\NEXUS', origin_source: 'codex', detected_stack: [], summary: '', worktrees: [], is_self: true, markers: [] },
            ],
            total: 1,
            roots: [],
            last_scanned_at: '',
          }),
          { status: 200 }
        );
      }
      return new Response(JSON.stringify({ providers: [], events: [], settings: {}, roles: [], handoffs: [], checkpoints: [] }), { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<App />);
    expect(await screen.findByRole('heading', { name: /Sign in to NEXUS/i })).toBeTruthy();

    const input = screen.getByLabelText('NEXUS API token') as HTMLInputElement;
    await act(async () => {
      fireEvent.change(input, { target: { value: 'bad-token' } });
      fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    });
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(input.value).toBe('');

    await act(async () => {
      fireEvent.change(input, { target: { value: 'valid-local-token-32chars-minimum!' } });
      fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    });
    expect(await screen.findByText('Protected Repo')).toBeTruthy();
    expect(screen.queryByRole('heading', { name: /Sign in to NEXUS/i })).toBeNull();
    expect(Array.from(store.values()).join('')).not.toContain('valid-local-token');

    // Sign out clears cookie cleanly and re-opens sign-in dialog.
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Open system and failover status' }));
    });
    fireEvent.click(screen.getByRole('button', { name: 'Security' }));
    const signOutBtn = await screen.findByRole('button', { name: 'Sign out' });
    await act(async () => {
      fireEvent.click(signOutBtn);
    });
    expect(await screen.findByRole('heading', { name: /Sign in to NEXUS/i })).toBeTruthy();
  });

  it('re-opens sign-in dialog on mid-session 401 and forwards typed getAuthHeaders() hook when registered', async () => {
    setAuthHeadersProvider(() => ({ Authorization: 'Bearer hook-secret-token' }));
    try {
      let rejectProtected = false;
      const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
        const u = String(url);
        if (u.includes('/api/auth/status')) {
          return new Response(JSON.stringify({ auth_required: true, authenticated: true }), { status: 200 });
        }
        if (rejectProtected && u.includes('/api/projects/rescan')) {
          return new Response(JSON.stringify({ error: 'auth_required' }), { status: 401 });
        }
        if (u.includes('/api/models') || u.includes('/api/threads')) {
          return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 });
        }
        if (u.includes('/api/projects')) {
          return new Response(JSON.stringify({ projects: [], total: 0, roots: [], last_scanned_at: '' }), { status: 200 });
        }
        return new Response(JSON.stringify({ providers: [], events: [], settings: {}, roles: [], handoffs: [], checkpoints: [] }), { status: 200 });
      });
      vi.stubGlobal('fetch', fetchMock);

      await authFetch('/api/v1/status');
      const firstCallInit = fetchMock.mock.calls[0]?.[1] as RequestInit | undefined;
      expect((firstCallInit?.headers as Record<string, string>)?.Authorization).toBe('Bearer hook-secret-token');

      render(<App />);
      await screen.findByText('What should we build next?');

      rejectProtected = true;
      await act(async () => {
        fireEvent.click(screen.getByTitle('Rescan workspace projects'));
      });
      expect(await screen.findByRole('heading', { name: /Sign in to NEXUS/i })).toBeTruthy();

      // Default Tauri IPC fallback (when __TAURI_INTERNALS__ exists and no override provider is registered)
      setAuthHeadersProvider(null);
      (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__ = {};
      try {
        const hdrs = await getAuthHeaders();
        expect(hdrs.Authorization).toBe('Bearer tauri-ipc-token-0123456789abcdef0123');
      } finally {
        delete (window as unknown as Record<string, unknown>).__TAURI_INTERNALS__;
      }
    } finally {
      setAuthHeadersProvider(null);
    }
  });
});
