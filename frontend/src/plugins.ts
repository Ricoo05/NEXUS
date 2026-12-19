import { authFetch } from './auth';

export interface PluginServer {
  name: string;
  transport: string;
  origins: string[];
  command: string;
  runnable: boolean;
  blocked_reason: string;
}

export interface PluginTool {
  id: string;
  server: string;
  name: string;
  origins: string[];
  description: string;
  read_only_hint: boolean;
  auto_approved: boolean;
}

export interface PluginCallResult {
  text: string;
  is_error: boolean;
  error?: string;
}

export type PluginCallState = 'pending_approval' | 'running' | 'done' | 'failed' | 'denied' | 'expired';

export interface PluginCall {
  id: string;
  tool: string;
  state: PluginCallState;
  approval_id: string;
  approval_status?: string;
  requested_by: string;
  args: string;
  result: PluginCallResult | null;
}

export interface PluginCatalog {
  servers: PluginServer[];
  tools: PluginTool[];
}

export type PluginResult<T> = { ok: true; data: T } | { ok: false; status: number; code: string; message: string };

export const TOOL_REQUESTED_EVENT = 'nexus:tool-requested';

const MESSAGES: Record<string, string> = {
  unknown_tool: 'That tool is not in the catalog. Refresh the tool list.',
  unknown_call: 'That call no longer exists.',
  approval_required: 'This call has not been approved yet.',
  denied: 'You denied this call, so it did not run.',
  not_runnable: 'This call already ran, was denied, or expired.',
  server_blocked: 'NEXUS will not run this server.',
  too_many_pending: 'Too many calls are waiting. Approve or deny some first.',
  timeout: 'The server did not answer in time.',
  server_unavailable: 'The server could not be started.',
  server_failed: 'The server stopped unexpectedly.',
  invalid_arguments: 'The tool rejected those arguments.',
};

export function describePluginError(code: string, detail?: string): string {
  const base = MESSAGES[code] ?? 'The request failed.';
  return code === 'invalid_arguments' && detail ? `${base} ${detail}` : base;
}

async function call<T>(path: string, init?: RequestInit): Promise<PluginResult<T>> {
  try {
    const res = await authFetch(path, init);
    let body: Record<string, unknown> = {};
    try {
      body = (await res.json()) as Record<string, unknown>;
    } catch {
      body = {};
    }
    if (!res.ok) {
      const code = typeof body.error === 'string' ? body.error : `http_${res.status}`;
      const detail = typeof body.detail === 'string' ? body.detail : undefined;
      return { ok: false, status: res.status, code, message: describePluginError(code, detail) };
    }
    return { ok: true, data: body as T };
  } catch {
    return { ok: false, status: 0, code: 'network', message: 'Could not reach NEXUS.' };
  }
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

export const pluginApi = {
  catalog: () => call<PluginCatalog>('/api/plugins'),
  rescan: () => call<PluginCatalog>('/api/plugins/rescan', { method: 'POST' }),
  refresh: (server?: string) =>
    call<PluginCatalog & { errors?: Record<string, string> }>('/api/plugins/refresh', json(server ? { server } : {})),
  calls: () => call<{ calls: PluginCall[] }>('/api/plugins/calls'),
  request: (tool: string, args: Record<string, unknown>) => call<PluginCall>('/api/plugins/calls', json({ tool, args })),
  decide: (approvalId: string, decision: 'approved' | 'denied') =>
    call<unknown>(`/api/v1/approvals/${encodeURIComponent(approvalId)}/decide`, json({ decision })),
  run: (callId: string) => call<PluginCall>(`/api/plugins/calls/${encodeURIComponent(callId)}/run`, { method: 'POST' }),
};

/** Approve, then run. Nothing runs unless the operator pressed this for this exact call. */
export async function approveAndRun(c: PluginCall): Promise<PluginResult<PluginCall>> {
  const decided = await pluginApi.decide(c.approval_id, 'approved');
  if (!decided.ok) return decided;
  return pluginApi.run(c.id);
}

/** Deny: record the decision only. The backend shows the call as denied without starting anything. */
export async function denyCall(c: PluginCall): Promise<PluginResult<unknown>> {
  return pluginApi.decide(c.approval_id, 'denied');
}

/** Pretty-print the redacted args string the API returns; falls back to the raw text. */
export function formatArgs(raw: string): string {
  try {
    return JSON.stringify(JSON.parse(raw), null, 2);
  } catch {
    return raw;
  }
}

/** Parse operator-typed arguments. Empty means no arguments; anything but a JSON object is refused. */
export function parseArgsInput(text: string): { ok: true; args: Record<string, unknown> } | { ok: false; message: string } {
  const trimmed = text.trim();
  if (!trimmed) return { ok: true, args: {} };
  try {
    const value: unknown = JSON.parse(trimmed);
    if (value && typeof value === 'object' && !Array.isArray(value)) return { ok: true, args: value as Record<string, unknown> };
    return { ok: false, message: 'Arguments must be a JSON object, like {"query": "text"}.' };
  } catch {
    return { ok: false, message: 'Arguments are not valid JSON.' };
  }
}
