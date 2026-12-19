import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { PluginsPanel } from './components/PluginsPanel';
import { TOOL_REQUESTED_EVENT, describePluginError, formatArgs, parseArgsInput } from './plugins';

interface Call {
  id: string;
  tool: string;
  state: string;
  approval_id: string;
  approval_status: string;
  requested_by: string;
  args: string;
  result: null | { text: string; is_error: boolean };
}

const catalog = {
  servers: [
    { name: 'docs', transport: 'stdio', origins: ['claude', 'codex'], command: 'npx', runnable: true, blocked_reason: '' },
    { name: 'agent-bridge', transport: 'stdio', origins: ['antigravity'], command: 'node', runnable: false, blocked_reason: 'privileged host bridge, never exposed to models' },
  ],
  tools: [
    { id: 'docs/search', server: 'docs', name: 'search', origins: ['claude', 'codex'], description: 'Search the docs', read_only_hint: true, auto_approved: false },
  ],
};

let calls: Call[];
let log: string[];

function respond(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
}

function installFetch(): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url);
      const method = init?.method ?? 'GET';
      log.push(`${method} ${u}`);
      if (u === '/api/plugins') return respond(catalog);
      if (u === '/api/plugins/calls' && method === 'GET') return respond({ calls });
      if (u === '/api/plugins/rescan') return respond(catalog);
      if (u === '/api/plugins/refresh') return respond({ ...catalog, errors: {} });
      if (u === '/api/plugins/calls' && method === 'POST') {
        const body = JSON.parse(String(init?.body));
        if (body.tool === 'docs/bad') return respond({ error: 'invalid_arguments', detail: 'missing required argument: query' }, 422);
        const created: Call = { id: 'call-new', tool: body.tool, state: 'pending_approval', approval_id: 'apr-new', approval_status: 'pending', requested_by: 'operator', args: JSON.stringify(body.args), result: null };
        calls = [...calls, created];
        return respond(created, 202);
      }
      const decide = u.match(/^\/api\/v1\/approvals\/(.+)\/decide$/);
      if (decide && method === 'POST') {
        const decision = JSON.parse(String(init?.body)).decision as string;
        calls = calls.map((c) => (c.approval_id === decide[1] ? { ...c, approval_status: decision, state: decision === 'denied' ? 'denied' : c.state } : c));
        return respond({ id: decide[1], status: decision });
      }
      const run = u.match(/^\/api\/plugins\/calls\/(.+)\/run$/);
      if (run && method === 'POST') {
        const done: Call = { ...calls.find((c) => c.id === run[1])!, state: 'done', result: { text: 'hello <b>x</b>', is_error: false } };
        calls = calls.map((c) => (c.id === done.id ? done : c));
        return respond(done);
      }
      return respond({ error: 'nope' }, 404);
    })
  );
}

describe('Plugins panel', () => {
  beforeEach(() => {
    calls = [
      { id: 'call-1', tool: 'docs/search', state: 'pending_approval', approval_id: 'apr-1', approval_status: 'pending', requested_by: 'claude', args: '{"query": "refund policy"}', result: null },
    ];
    log = [];
    installFetch();
    const store = new Map<string, string>();
    vi.stubGlobal('localStorage', { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v), removeItem: (k: string) => void store.delete(k), clear: () => store.clear() });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows servers with their sources, blocked ones greyed with the reason, and tools', async () => {
    render(<PluginsPanel onNotify={vi.fn()} />);
    expect(await screen.findByTestId('server-docs')).toBeTruthy();
    expect(screen.getAllByLabelText('configured in: claude, codex')).toHaveLength(2); // the server and its tool
    expect(screen.getByTestId('server-agent-bridge').textContent).toContain('Blocked: privileged host bridge');
    expect(screen.getByTestId('tool-docs/search').textContent).toContain('server says read-only (not verified)');
  });

  it('never runs anything until the operator approves, and shows the args first', async () => {
    render(<PluginsPanel onNotify={vi.fn()} />);
    const card = await screen.findByTestId('approval-call-1');
    expect(card.textContent).toContain('refund policy');
    expect(card.textContent).toContain('asked by claude');
    expect(log.some((l) => l.includes('/run'))).toBe(false);
    expect(log.some((l) => l.includes('/decide'))).toBe(false);
  });

  it('approve decides first, then runs, and shows the result as plain text', async () => {
    const notify = vi.fn();
    render(<PluginsPanel onNotify={notify} />);
    await screen.findByTestId('approval-call-1');
    await act(async () => {
      fireEvent.click(screen.getByText('Approve and run'));
    });
    await waitFor(() => expect(notify).toHaveBeenCalledWith('info', 'docs/search finished.'));
    const decideAt = log.findIndex((l) => l.includes('/api/v1/approvals/apr-1/decide'));
    const runAt = log.findIndex((l) => l.includes('/api/plugins/calls/call-1/run'));
    expect(decideAt).toBeGreaterThanOrEqual(0);
    expect(runAt).toBeGreaterThan(decideAt);
    const row = await screen.findByTestId('call-call-1');
    expect(row.textContent).toContain('hello <b>x</b>'); // shown literally, not as markup
    expect(row.querySelector('b')).toBeNull();
  });

  it('deny records the denial and never calls run', async () => {
    const notify = vi.fn();
    render(<PluginsPanel onNotify={notify} />);
    await screen.findByTestId('approval-call-1');
    await act(async () => {
      fireEvent.click(screen.getByText('Deny'));
    });
    await waitFor(() => expect(notify).toHaveBeenCalledWith('info', 'Denied docs/search.'));
    expect(log.some((l) => l.includes('/run'))).toBe(false);
    await waitFor(() => expect(screen.queryByTestId('approval-call-1')).toBeNull());
  });

  it('lets the operator request a call, refusing bad JSON locally and showing server errors', async () => {
    const notify = vi.fn();
    render(<PluginsPanel onNotify={notify} />);
    await screen.findByTestId('tool-docs/search');
    fireEvent.click(screen.getByText('Request a call…'));
    fireEvent.change(screen.getByLabelText('Arguments (JSON object)'), { target: { value: '[1]' } });
    await act(async () => {
      fireEvent.click(screen.getByText('Request approval'));
    });
    expect((await screen.findByRole('alert')).textContent).toContain('JSON object');
    expect(log.filter((l) => l === 'POST /api/plugins/calls')).toHaveLength(0);
    fireEvent.change(screen.getByLabelText('Arguments (JSON object)'), { target: { value: '{"query": "x"}' } });
    await act(async () => {
      fireEvent.click(screen.getByText('Request approval'));
    });
    await waitFor(() => expect(notify).toHaveBeenCalledWith('info', 'Requested docs/search. Approve it below to run it.'));
    expect(await screen.findByTestId('approval-call-new')).toBeTruthy();
  });

  it('Refresh says it starts servers; Rescan says it does not; a model request refreshes the list at once', async () => {
    const notify = vi.fn();
    render(<PluginsPanel onNotify={notify} />);
    await screen.findByTestId('approval-call-1');
    expect(screen.getByText('Refresh tools (starts servers)').getAttribute('title')).toContain('Starts each runnable server');
    expect(screen.getByText('Rescan configs').getAttribute('title')).toContain('Starts nothing');
    calls = [...calls, { id: 'call-2', tool: 'docs/search', state: 'pending_approval', approval_id: 'apr-2', approval_status: 'pending', requested_by: 'codex', args: '{}', result: null }];
    act(() => {
      window.dispatchEvent(new CustomEvent(TOOL_REQUESTED_EVENT));
    });
    expect(await screen.findByTestId('approval-call-2')).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByText('Rescan configs'));
    });
    await waitFor(() => expect(notify).toHaveBeenCalledWith('info', 'Re-read provider configs. No server was started.'));
  });
});

describe('plugin helpers', () => {
  it('parses operator arguments strictly', () => {
    expect(parseArgsInput('')).toEqual({ ok: true, args: {} });
    expect(parseArgsInput('{"a":1}')).toEqual({ ok: true, args: { a: 1 } });
    for (const bad of ['[1]', '"x"', '1', '{nope', 'null']) expect(parseArgsInput(bad).ok).toBe(false);
  });
  it('formats args and maps errors to plain language', () => {
    expect(formatArgs('{"a":1}')).toBe('{\n  "a": 1\n}');
    expect(formatArgs('not json {')).toBe('not json {');
    expect(describePluginError('approval_required')).toContain('not been approved');
    expect(describePluginError('invalid_arguments', 'missing x')).toContain('missing x');
    expect(describePluginError('something_new')).toBe('The request failed.');
  });
});
