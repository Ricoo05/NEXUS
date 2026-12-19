import { api } from './api';
import { authFetch } from './auth';
import { TOOL_REQUESTED_EVENT } from './plugins';
import { DEFAULT_MODELS, EFFORT_LEVELS } from './models';
import { PROVIDER_IDS, isProviderId } from './providers';
import type { ProviderId } from './types';
import type {
  ComposerConfig,
  ExecutionModeV2,
  FailoverHop,
  FileDiffCard,
  MessageRouting,
  ModelCatalogResponse,
  ModelOption,
  PresetKey,
  ProviderContribution,
  ProviderExecutionMode,
  ProviderSelection,
  ReasoningEffort,
  SynthesisConsensus,
  ThreadMessage,
  ThreadRecord,
  TopicCheckResult,
  TopicMetadata,
} from './v2Types';

const LOCAL_THREADS_KEY = 'nexus.v2.threads.v2';

function readLocalThreads(): ThreadRecord[] {
  try {
    const raw = window.localStorage.getItem(LOCAL_THREADS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? (parsed as ThreadRecord[]) : [];
  } catch {
    return [];
  }
}

function writeLocalThreads(threads: ThreadRecord[]): void {
  try {
    window.localStorage.setItem(LOCAL_THREADS_KEY, JSON.stringify(threads.slice(0, 100)));
  } catch {
    // ignore storage quota errors
  }
}

export function saveLocalThread(thread: ThreadRecord): void {
  const all = readLocalThreads().filter((t) => t.id !== thread.id);
  writeLocalThreads([{ ...thread, updatedAt: new Date().toISOString() }, ...all]);
}

export function deleteLocalThread(id: string): void {
  writeLocalThreads(readLocalThreads().filter((t) => t.id !== id));
}

function asEffort(value: unknown): ReasoningEffort {
  const s = String(value ?? 'medium');
  return (EFFORT_LEVELS as readonly string[]).includes(s) ? (s as ReasoningEffort) : 'medium';
}

function asAgentStatus(value: unknown): ProviderContribution['status'] {
  const s = String(value ?? 'done');
  if (s === 'running' || s === 'thinking') return 'thinking';
  if (s === 'failed' || s === 'quota' || s === 'timeout' || s === 'error') return 'error';
  if (s === 'skipped') return 'skipped';
  return 'done';
}

/** Parse `GET /api/models` per CONTRACT.md §1 (`providers` object keyed by provider id). */
export async function fetchModelCatalog(): Promise<ModelCatalogResponse> {
  const fallback: ModelCatalogResponse = {
    models: DEFAULT_MODELS,
    executionModes: { claude: 'local_cli', antigravity: 'local_cli', codex: 'local_cli' },
    customAllowed: { claude: true, antigravity: true, codex: true },
    presets: {},
    source: 'default_catalog',
  };
  try {
    const res = await authFetch('/api/models');
    if (!res.ok) return fallback;
    const data = (await res.json()) as {
      providers?: Record<string, Record<string, unknown>>;
      presets?: Record<string, Record<string, { enabled?: boolean; model?: string; effort?: string }>>;
    };
    if (!data?.providers || typeof data.providers !== 'object') return fallback;

    const models: ModelOption[] = [];
    const executionModes: Record<ProviderId, ProviderExecutionMode> = {
      claude: 'local_cli',
      antigravity: 'local_cli',
      codex: 'local_cli',
    };
    const customAllowed: Record<ProviderId, boolean> = {
      claude: true,
      antigravity: true,
      codex: true,
    };

    for (const pid of PROVIDER_IDS) {
      const entry = data.providers[pid];
      if (!entry) continue;
      if (entry.execution_mode === 'byok_api' || entry.execution_mode === 'local_cli') {
        executionModes[pid] = entry.execution_mode;
      }
      if (typeof entry.custom_model_allowed === 'boolean') {
        customAllowed[pid] = entry.custom_model_allowed;
      }
      const rawModels = Array.isArray(entry.models) ? entry.models : [];
      for (const m of rawModels) {
        if (!m || typeof m !== 'object') continue;
        const o = m as Record<string, unknown>;
        const id = String(o.id ?? '').trim();
        if (!id) continue;
        const efforts = Array.isArray(o.efforts)
          ? o.efforts.map((e) => String(e)).filter((e): e is ReasoningEffort => (EFFORT_LEVELS as readonly string[]).includes(e))
          : [...EFFORT_LEVELS];
        models.push({
          id,
          label: String(o.label ?? id),
          provider: pid,
          efforts: efforts.length ? efforts : [...EFFORT_LEVELS],
          defaultEffort: asEffort(o.default_effort),
          source: typeof o.source === 'string' ? o.source : undefined,
          verified: typeof o.verified === 'boolean' ? o.verified : undefined,
          available: true,
        });
      }
    }

    const presets: ModelCatalogResponse['presets'] = {};
    if (data.presets && typeof data.presets === 'object') {
      for (const key of ['fast', 'balanced', 'max_intelligence'] as const) {
        const pObj = data.presets[key];
        if (!pObj) continue;
        const mapped = {} as Record<ProviderId, ProviderSelection>;
        let valid = true;
        for (const pid of PROVIDER_IDS) {
          const item = pObj[pid];
          if (!item?.model) {
            valid = false;
            break;
          }
          mapped[pid] = {
            enabled: item.enabled !== false,
            model: String(item.model),
            effort: asEffort(item.effort),
          };
        }
        if (valid) presets[key] = mapped;
      }
    }

    if (!models.length) return fallback;
    return { models, executionModes, customAllowed, presets, source: 'live_api' };
  } catch {
    return fallback;
  }
}

function normalizeContractThread(raw: Record<string, unknown>): ThreadRecord | null {
  const id = String(raw.id ?? '').trim();
  if (!id) return null;
  const now = new Date().toISOString();
  return {
    id,
    title: String(raw.title ?? 'Untitled thread'),
    projectId: String(raw.project_id ?? 'all-projects'),
    mode: (typeof raw.last_mode === 'string' ? raw.last_mode : 'council') as ExecutionModeV2,
    createdAt: String(raw.created_at ?? now),
    updatedAt: String(raw.updated_at ?? now),
    messageCount: typeof raw.message_count === 'number' ? raw.message_count : undefined,
    messages: [],
    source: 'live_api',
  };
}

function parseRouting(raw: unknown): MessageRouting | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const r = raw as Record<string, unknown>;
  if (typeof r.requested !== 'string' && typeof r.resolved !== 'string') return undefined;
  const adjustments: Record<string, string> = {};
  if (r.effort_adjustments && typeof r.effort_adjustments === 'object') {
    for (const [k, v] of Object.entries(r.effort_adjustments as Record<string, unknown>)) {
      if (typeof v === 'string' && v) adjustments[k] = v;
    }
  }
  return {
    requested: String(r.requested ?? 'auto'),
    resolved: String(r.resolved ?? ''),
    reason: String(r.reason ?? ''),
    order: Array.isArray(r.order) ? r.order.map(String) : undefined,
    effort_adjustments: Object.keys(adjustments).length ? adjustments : undefined,
  };
}

function parseConsensus(raw: unknown): SynthesisConsensus | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const c = raw as Record<string, unknown>;
  if (typeof c.score !== 'number' && typeof c.level !== 'string') return undefined;
  const centrality: Record<string, number> = {};
  if (c.centrality && typeof c.centrality === 'object') {
    for (const [k, v] of Object.entries(c.centrality as Record<string, unknown>)) {
      if (typeof v === 'number') centrality[k] = v;
    }
  }
  return {
    score: typeof c.score === 'number' ? c.score : 0,
    level: String(c.level ?? 'single'),
    central: typeof c.central === 'string' ? c.central : null,
    outliers: Array.isArray(c.outliers) ? c.outliers.map(String) : [],
    centrality: Object.keys(centrality).length ? centrality : undefined,
  };
}

function parseTopic(raw: unknown): TopicMetadata | undefined {
  if (!raw || typeof raw !== 'object') return undefined;
  const t = raw as Record<string, unknown>;
  if (typeof t.shift !== 'boolean' && typeof t.fresh_context !== 'boolean') return undefined;
  return {
    shift: Boolean(t.shift),
    score: typeof t.score === 'number' ? t.score : 0,
    reason: typeof t.reason === 'string' ? t.reason : '',
    fresh_context: Boolean(t.fresh_context),
    new_thread_suggested: typeof t.new_thread_suggested === 'boolean' ? t.new_thread_suggested : undefined,
  };
}

/** Expand a CONTRACT.md §2 message object (one turn = user prompt + synthesis/agents) into UI messages. */
export function expandContractMessage(raw: Record<string, unknown>): ThreadMessage[] {
  const id = String(raw.id ?? `msg-${Date.now()}`);
  const createdAt = String(raw.created_at ?? new Date().toISOString());
  const mode = (typeof raw.mode === 'string' ? raw.mode : 'council') as ExecutionModeV2;
  const preset = (typeof raw.preset === 'string' ? raw.preset : 'balanced') as PresetKey;
  const projectId = typeof raw.project_id === 'string' ? raw.project_id : undefined;
  const simulated = Boolean(raw.simulated);

  const userMsg: ThreadMessage = {
    id: `${id}-user`,
    role: 'user',
    content: String(raw.prompt ?? ''),
    createdAt,
    mode,
    preset,
    projectId,
    simulated,
  };

  const agentsObj = (raw.agents && typeof raw.agents === 'object' ? raw.agents : {}) as Record<string, Record<string, unknown>>;
  const contributions: ProviderContribution[] = [];
  for (const pid of PROVIDER_IDS) {
    const a = agentsObj[pid];
    if (!a) continue;
    contributions.push({
      provider: pid,
      model: String(a.model ?? ''),
      effort: asEffort(a.effort),
      status: asAgentStatus(a.status),
      content: String(a.text ?? ''),
      reasoningSummary: typeof a.reasoning_summary === 'string' ? a.reasoning_summary : null,
      errorCode: typeof a.error_code === 'string' ? a.error_code : null,
      latencyMs: typeof a.duration_ms === 'number' ? a.duration_ms : undefined,
      diffRef: typeof a.diff_ref === 'string' ? a.diff_ref : null,
    });
  }

  const synth = (raw.synthesis && typeof raw.synthesis === 'object' ? raw.synthesis : null) as Record<string, unknown> | null;
  const diffObj = (raw.diff && typeof raw.diff === 'object' ? raw.diff : null) as { parts?: Array<Record<string, unknown>>; summary?: string } | null;
  const diffs: FileDiffCard[] = [];
  if (diffObj?.parts) {
    for (const part of diffObj.parts) {
      const files = Array.isArray(part.files) ? part.files : [];
      const p = String(part.provider ?? '');
      for (const f of files) {
        diffs.push({
          path: String(f),
          additions: 0,
          deletions: 0,
          diff: typeof part.diff_ref === 'string' ? `ref: ${part.diff_ref}` : '',
          provider: isProviderId(p) ? p : undefined,
          branch: typeof part.branch === 'string' ? part.branch : undefined,
        });
      }
    }
  }

  const status = String(raw.status ?? 'done');
  const routing = parseRouting(raw.routing);
  const consensus = parseConsensus(synth?.consensus);
  const topic = parseTopic(raw.topic);
  const assistantMsg: ThreadMessage = {
    id,
    role: 'assistant',
    content: synth && typeof synth.text === 'string' ? synth.text : '',
    createdAt,
    mode,
    preset,
    projectId,
    simulated,
    contributions,
    synthesisBasis: synth && Array.isArray(synth.basis) ? synth.basis.map(String) : undefined,
    routing,
    consensus,
    hedged: Boolean(synth?.hedged),
    topic,
    synthesizer: synth && typeof synth.synthesizer === 'string' ? synth.synthesizer : null,
    skippedSynthesis: synth && typeof synth.skipped_synthesis === 'string' ? synth.skipped_synthesis : null,
    degradedSynthesis: synth && typeof synth.degraded === 'string' ? synth.degraded : null,
    failover: Array.isArray(raw.failover) ? (raw.failover as FailoverHop[]) : undefined,
    diffs: diffs.length ? diffs : undefined,
    diffSummary: diffObj?.summary,
    streaming: status === 'queued' || status === 'running',
    source: 'live_api',
  };

  return [userMsg, assistantMsg];
}

export async function fetchThreads(projectId?: string): Promise<{ threads: ThreadRecord[]; source: 'live_api' | 'local' }> {
  try {
    const qs = projectId && projectId !== 'all-projects' ? `?project_id=${encodeURIComponent(projectId)}&limit=50` : '?limit=50';
    const res = await authFetch(`/api/threads${qs}`);
    if (!res.ok) return { threads: readLocalThreads(), source: 'local' };
    const data = (await res.json()) as { threads?: Array<Record<string, unknown>> };
    const arr = Array.isArray(data?.threads) ? data.threads : [];
    return {
      threads: arr.map(normalizeContractThread).filter((t): t is ThreadRecord => !!t),
      source: 'live_api',
    };
  } catch {
    return { threads: readLocalThreads(), source: 'local' };
  }
}

export async function fetchThreadMessages(threadId: string): Promise<ThreadMessage[] | null> {
  try {
    const res = await authFetch(`/api/threads/${encodeURIComponent(threadId)}`);
    if (!res.ok) return null;
    const data = (await res.json()) as { messages?: Array<Record<string, unknown>> };
    const rawMsgs = Array.isArray(data?.messages) ? data.messages : [];
    return rawMsgs.flatMap(expandContractMessage);
  } catch {
    return null;
  }
}

export async function createThread(projectId: string, title: string, mode: ExecutionModeV2): Promise<ThreadRecord> {
  const now = new Date().toISOString();
  try {
    const res = await authFetch('/api/threads', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_id: projectId, title }),
    });
    if (res.ok) {
      const parsed = normalizeContractThread((await res.json()) as Record<string, unknown>);
      if (parsed) return { ...parsed, mode };
    }
  } catch {
    // fall through to local thread
  }
  const local: ThreadRecord = {
    id: `local-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
    title,
    projectId,
    mode,
    createdAt: now,
    updatedAt: now,
    messages: [],
    source: 'local',
  };
  saveLocalThread(local);
  return local;
}

export async function deleteThread(id: string): Promise<void> {
  deleteLocalThread(id);
  try {
    await authFetch(`/api/threads/${encodeURIComponent(id)}`, { method: 'DELETE' });
  } catch {
    // best effort
  }
}

export async function cancelThreadMessage(threadId: string, messageId?: string): Promise<boolean> {
  try {
    const res = await authFetch(`/api/threads/${encodeURIComponent(threadId)}/cancel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(messageId ? { message_id: messageId } : {}),
    });
    if (!res.ok) return false;
    const data = (await res.json()) as { cancelled?: boolean };
    return Boolean(data.cancelled);
  } catch {
    return false;
  }
}

export interface StreamCallbacks {
  onAssistantUpdate: (msg: ThreadMessage) => void;
  onReplacePlaceholder?: (oldId: string, newMsg: ThreadMessage) => void;
  onMessageIdAssigned?: (messageId: string) => void;
}

export async function checkThreadTopic(
  threadId: string,
  prompt: string,
  projectId?: string
): Promise<TopicCheckResult | null> {
  try {
    const res = await authFetch(`/api/threads/${encodeURIComponent(threadId)}/topic-check`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        prompt,
        ...(projectId ? { project_id: projectId } : {}),
      }),
    });
    if (!res.ok) return null;
    const data = (await res.json()) as Record<string, unknown>;
    return {
      shift: Boolean(data.shift),
      score: typeof data.score === 'number' ? data.score : 0,
      reason: typeof data.reason === 'string' ? data.reason : '',
      enabled: data.enabled !== false,
      project_id: typeof data.project_id === 'string' ? data.project_id : undefined,
    };
  } catch {
    return null;
  }
}

/**
 * Send a prompt per CONTRACT.md §3 & §4 (`POST /api/threads/{id}/messages` → 202 + `stream_url`).
 * - Handles `409 dispatch_unavailable` honestly without fabricating responses (UI offers Simulated Preview).
 * - If `/api/threads` is absent (404/405), falls back to real `POST /api/v1/plans/submit`.
 */
export async function sendThreadPrompt(
  thread: ThreadRecord,
  prompt: string,
  config: ComposerConfig,
  callbacks: StreamCallbacks,
  options?: { simulate?: boolean; signal?: AbortSignal; keepContext?: boolean }
): Promise<ThreadMessage> {
  const simulate = Boolean(options?.simulate);
  const assistantId = `msg-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
  const activeProviders: ProviderId[] =
    config.mode === 'single' ? [config.primary] : PROVIDER_IDS.filter((p) => config.providers[p].enabled);

  const initial: ThreadMessage = {
    id: assistantId,
    role: 'assistant',
    content: '',
    createdAt: new Date().toISOString(),
    mode: config.mode,
    preset: config.preset,
    projectId: thread.projectId,
    simulated: simulate,
    contributions: activeProviders.map((p) => ({
      provider: p,
      model: config.providers[p].model,
      effort: config.providers[p].effort,
      status: 'thinking',
      content: '',
    })),
    streaming: true,
    synthesisStarted: false,
    startedAtMs: Date.now(),
    source: 'live_api',
  };
  callbacks.onAssistantUpdate({ ...initial });

  if (thread.source === 'live_api') {
    try {
      const res = await authFetch(`/api/threads/${encodeURIComponent(thread.id)}/messages`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          prompt,
          project_id: thread.projectId,
          mode: config.mode,
          preset: config.preset,
          provider_configs: config.providers,
          primary: config.primary,
          simulate,
          ...(options?.keepContext ? { keep_context: true } : {}),
        }),
        signal: options?.signal,
      });

      if (res.status === 202 || res.ok) {
        const body = (await res.json()) as {
          message_id?: string;
          stream_url?: string;
          simulated?: boolean;
          new_thread_suggested?: boolean;
          topic?: Record<string, unknown>;
        };
        if (body.stream_url) {
          const realId = body.message_id ?? assistantId;
          const initialTopic =
            parseTopic(body.topic) ??
            (body.new_thread_suggested
              ? { shift: true, score: 0, reason: 'new topic', fresh_context: true, new_thread_suggested: true }
              : undefined);
          const streamMsg: ThreadMessage = {
            ...initial,
            id: realId,
            simulated: Boolean(body.simulated ?? simulate),
            topic: initialTopic,
          };
          if (realId !== assistantId && callbacks.onReplacePlaceholder) {
            callbacks.onReplacePlaceholder(assistantId, streamMsg);
          } else {
            callbacks.onAssistantUpdate(streamMsg);
          }
          callbacks.onMessageIdAssigned?.(realId);
          return await consumeContractSse(body.stream_url, streamMsg, callbacks, options?.signal);
        }
      }

      if (res.status === 409) {
        let errJson: { error?: string; reason?: string } = {};
        try {
          errJson = (await res.json()) as { error?: string; reason?: string };
        } catch {
          // ignore
        }
        const reason = errJson.reason ?? errJson.error ?? 'dispatch_unavailable';
        const blocked: ThreadMessage = {
          ...initial,
          streaming: false,
          dispatchBlockedReason: reason,
          content: `Live dispatch is currently **fail-closed** (\`${reason}\`). No provider CLI was executed.\n\nYou can run a **Simulated Preview** below to test the ${config.mode} flow without touching credits or files.`,
          contributions: initial.contributions?.map((c) => ({ ...c, status: 'skipped' })),
        };
        callbacks.onAssistantUpdate(blocked);
        return blocked;
      }

      if (res.status !== 404 && res.status !== 405) {
        let detail = `HTTP ${res.status}`;
        try {
          const err = (await res.json()) as { detail?: string; error?: string };
          detail = err.detail ?? err.error ?? detail;
        } catch {
          // ignore
        }
        const failed: ThreadMessage = {
          ...initial,
          streaming: false,
          content: `Request rejected: ${detail}`,
          contributions: initial.contributions?.map((c) => ({ ...c, status: 'error', error: detail })),
        };
        callbacks.onAssistantUpdate(failed);
        return failed;
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        const cancelled: ThreadMessage = {
          ...initial,
          streaming: false,
          content: initial.content || '_Cancelled._',
          contributions: initial.contributions?.map((c) => (c.status === 'thinking' ? { ...c, status: 'skipped' } : c)),
        };
        callbacks.onAssistantUpdate(cancelled);
        return cancelled;
      }
    }
  }

  // Honest fallback to existing coordinator planner (`POST /api/v1/plans/submit`).
  try {
    const plan = await api.submitPlan(thread.projectId === 'all-projects' ? 'default' : thread.projectId, prompt);
    const taskLines = plan.tasks.map((t) => `- **\`${t.id}\`** → \`${t.provider}\` (${t.status}) — ${t.objective}`);
    const gateNote = plan.dispatch_ready
      ? 'Dispatch is **enabled** on this coordinator.'
      : `Dispatch stays **fail-closed** (\`${plan.dispatch_reason}\`). No provider CLI was launched.`;
    const finalMsg: ThreadMessage = {
      id: assistantId,
      role: 'assistant',
      createdAt: new Date().toISOString(),
      mode: config.mode,
      preset: config.preset,
      projectId: thread.projectId,
      source: 'plan_fallback',
      streaming: false,
      content: [
        `### Planned on Live Coordinator`,
        '',
        `The unified \`/api/threads\` council endpoint is not live on this backend yet, so your prompt was persisted directly to the real NEXUS scheduler (\`POST /api/v1/plans/submit\`).`,
        '',
        ...taskLines,
        '',
        `> ${gateNote}`,
      ].join('\n'),
      contributions: activeProviders.map((p) => {
        const assigned = plan.tasks.filter((t) => t.provider === p);
        return {
          provider: p,
          model: config.providers[p].model,
          effort: config.providers[p].effort,
          status: 'done',
          content: assigned.length
            ? assigned.map((t) => `- **${t.id}**: ${t.objective}`).join('\n')
            : '_No subtask assigned in this decomposition._',
        };
      }),
    };
    callbacks.onAssistantUpdate(finalMsg);
    return finalMsg;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    const failed: ThreadMessage = {
      ...initial,
      source: 'plan_fallback',
      streaming: false,
      content: `Unable to reach the NEXUS backend: ${msg}`,
      contributions: initial.contributions?.map((c) => ({ ...c, status: 'error', error: msg })),
    };
    callbacks.onAssistantUpdate(failed);
    return failed;
  }
}

/** Consume CONTRACT.md §4 SSE events cleanly via fetch stream (supports AbortSignal & exact event names). */
export async function consumeContractSse(
  streamUrl: string,
  initial: ThreadMessage,
  callbacks: StreamCallbacks,
  signal?: AbortSignal
): Promise<ThreadMessage> {
  const url = streamUrl;
  const res = await authFetch(url, {
    headers: { Accept: 'text/event-stream' },
    signal,
  });
  if (!res.ok || !res.body) {
    const failed: ThreadMessage = { ...initial, streaming: false, content: `Stream unavailable (HTTP ${res.status}).` };
    callbacks.onAssistantUpdate(failed);
    return failed;
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let current: ThreadMessage = { ...initial, contributions: [...(initial.contributions ?? [])] };

  const upsertAgent = (pid: ProviderId, patch: Partial<ProviderContribution>) => {
    const list = [...(current.contributions ?? [])];
    const idx = list.findIndex((c) => c.provider === pid);
    if (idx >= 0) list[idx] = { ...list[idx], ...patch };
    else {
      list.push({
        provider: pid,
        model: patch.model ?? '',
        effort: patch.effort ?? 'medium',
        status: patch.status ?? 'thinking',
        content: patch.content ?? '',
        ...patch,
      });
    }
    current = { ...current, contributions: list };
  };

  const applyEvent = (eventName: string, rawData: string) => {
    let data: Record<string, unknown>;
    try {
      data = JSON.parse(rawData) as Record<string, unknown>;
    } catch {
      return;
    }
    if (typeof data.simulated === 'boolean') current = { ...current, simulated: data.simulated };
    const pid = typeof data.provider === 'string' && isProviderId(data.provider) ? data.provider : null;

    switch (eventName) {
      case 'agent_started':
        if (data.synth === true || data.role === 'synthesizer') {
          current = { ...current, synthesisStarted: true };
          callbacks.onAssistantUpdate(current);
          break;
        }
        if (pid) {
          upsertAgent(pid, {
            status: 'thinking',
            model: String(data.model ?? ''),
            effort: asEffort(data.effort),
            role: typeof data.role === 'string' ? data.role : undefined,
          });
          callbacks.onAssistantUpdate(current);
        }
        break;
      case 'agent_delta':
        if (pid) {
          const prev = current.contributions?.find((c) => c.provider === pid)?.content ?? '';
          if (data.channel === 'reasoning_summary') {
            upsertAgent(pid, { reasoningSummary: String(data.text ?? '') });
          } else {
            upsertAgent(pid, { content: prev + String(data.text ?? ''), status: 'thinking' });
          }
          callbacks.onAssistantUpdate(current);
        }
        break;
      case 'agent_done':
        if (data.synth === true || data.role === 'synthesizer') break;
        if (pid) {
          const prev = current.contributions?.find((c) => c.provider === pid)?.content ?? '';
          upsertAgent(pid, {
            status: asAgentStatus(data.status),
            content: typeof data.text === 'string' ? data.text : prev,
            errorCode: typeof data.error_code === 'string' ? data.error_code : null,
            latencyMs: typeof data.duration_ms === 'number' ? data.duration_ms : undefined,
            diffRef: typeof data.diff_ref === 'string' ? data.diff_ref : null,
          });
          callbacks.onAssistantUpdate(current);
        }
        break;
      case 'provisional_answer': {
        if (!current.synthesisStarted) {
          current = {
            ...current,
            content: String(data.text ?? ''),
            provisional: true,
            provisionalProvider: typeof data.provider === 'string' ? data.provider : undefined,
            synthesisBasis: Array.isArray(data.basis) ? data.basis.map(String) : current.synthesisBasis,
          };
          callbacks.onAssistantUpdate(current);
        }
        break;
      }
      case 'hedge_started': {
        current = {
          ...current,
          hedge: {
            from: String(data.from ?? ''),
            to: String(data.to ?? ''),
            afterMs: Number(data.after_ms ?? 0),
          },
        };
        callbacks.onAssistantUpdate(current);
        break;
      }
      case 'failover_triggered':
        current = {
          ...current,
          failover: [
            ...(current.failover ?? []),
            {
              from: String(data.from ?? ''),
              to: String(data.to ?? ''),
              reason: String(data.reason ?? ''),
              checkpoint_id: typeof data.checkpoint_id === 'string' ? data.checkpoint_id : undefined,
              at: typeof data.ts === 'string' ? data.ts : undefined,
            },
          ],
        };
        callbacks.onAssistantUpdate(current);
        break;
      case 'synthesis_started':
        current = { ...current, synthesisStarted: true };
        callbacks.onAssistantUpdate(current);
        break;
      case 'synthesis_delta': {
        const baseContent = current.provisional ? '' : current.content;
        current = {
          ...current,
          synthesisStarted: true,
          provisional: false,
          provisionalProvider: undefined,
          content: baseContent + String(data.text ?? ''),
        };
        callbacks.onAssistantUpdate(current);
        break;
      }
      case 'synthesis_done': {
        const consensus = parseConsensus(data.consensus);
        const finalText = typeof data.text === 'string' && data.text
          ? data.text
          : (current.provisional ? '' : current.content);
        current = {
          ...current,
          synthesisStarted: true,
          provisional: false,
          provisionalProvider: undefined,
          hedged: typeof data.hedged === 'boolean' ? data.hedged : current.hedged,
          content: finalText,
          synthesisBasis: Array.isArray(data.basis) ? data.basis.map(String) : current.synthesisBasis,
          consensus: consensus ?? current.consensus,
          synthesizer: typeof data.synthesizer === 'string' ? data.synthesizer : current.synthesizer,
          skippedSynthesis: typeof data.skipped_synthesis === 'string' ? data.skipped_synthesis : current.skippedSynthesis,
          degradedSynthesis: typeof data.degraded === 'string' ? data.degraded : current.degradedSynthesis,
        };
        callbacks.onAssistantUpdate(current);
        break;
      }
      case 'diff_ready': {
        const diffObj = data.diff as { parts?: Array<Record<string, unknown>>; summary?: string } | undefined;
        if (diffObj?.parts) {
          const diffs: FileDiffCard[] = [];
          for (const part of diffObj.parts) {
            const p = String(part.provider ?? '');
            for (const f of Array.isArray(part.files) ? part.files : []) {
              diffs.push({
                path: String(f),
                additions: 0,
                deletions: 0,
                diff: typeof part.diff_ref === 'string' ? `ref: ${part.diff_ref}` : '',
                provider: isProviderId(p) ? p : undefined,
                branch: typeof part.branch === 'string' ? part.branch : undefined,
              });
            }
          }
          current = { ...current, diffs, diffSummary: diffObj.summary };
          callbacks.onAssistantUpdate(current);
        }
        break;
      }
      case 'error': {
        const errMsg = `Run error (${String(data.code ?? 'error')}): ${String(data.msg ?? '')}`;
        current = {
          ...current,
          errorText: errMsg,
          provisional: false,
          provisionalProvider: undefined,
          content: (current.provisional ? '' : current.content) || errMsg,
          contributions: current.contributions?.map((c) => (c.status === 'thinking' ? { ...c, status: 'skipped' } : c)),
        };
        callbacks.onAssistantUpdate(current);
        break;
      }
      case 'tool_requested':
        // A model asked for a tool. Nothing has run; tell the UI so the approval card can appear.
        if (typeof window !== 'undefined') window.dispatchEvent(new CustomEvent(TOOL_REQUESTED_EVENT));
        break;
      case 'message_done':
        if (data.message && typeof data.message === 'object') {
          const expanded = expandContractMessage(data.message as Record<string, unknown>);
          const asst = expanded.find((m) => m.role === 'assistant');
          if (asst) {
            const preservedContent = asst.content || current.errorText || (current.provisional ? '' : current.content);
            const mergedContribs = (asst.contributions && asst.contributions.length > 0)
              ? asst.contributions
              : (current.contributions?.map((c) => (c.status === 'thinking' ? { ...c, status: 'skipped' as const } : c)) ?? []);
            current = {
              ...asst,
              content: preservedContent,
              errorText: current.errorText,
              hedge: current.hedge,
              hedged: asst.hedged || current.hedged,
              topic: asst.topic ?? current.topic,
              provisional: false,
              provisionalProvider: undefined,
              contributions: mergedContribs,
              streaming: false,
            };
            callbacks.onAssistantUpdate(current);
            return;
          }
        }
        current = {
          ...current,
          provisional: false,
          provisionalProvider: undefined,
          content: current.provisional ? '' : current.content,
          streaming: false,
          contributions: current.contributions?.map((c) => (c.status === 'thinking' ? { ...c, status: 'skipped' } : c)),
        };
        callbacks.onAssistantUpdate(current);
        break;
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? '';
      for (const frame of frames) {
        let eventName = 'message';
        const dataLines: string[] = [];
        for (const line of frame.split(/\r?\n/)) {
          if (line.startsWith(':')) continue;
          if (line.startsWith('event:')) eventName = line.slice(6).trim();
          else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
        }
        if (dataLines.length) applyEvent(eventName, dataLines.join('\n'));
      }
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      const cancelled: ThreadMessage = {
        ...current,
        provisional: false,
        provisionalProvider: undefined,
        streaming: false,
        content: (current.provisional ? '' : current.content) || '_Cancelled._',
        contributions: current.contributions?.map((c) => (c.status === 'thinking' ? { ...c, status: 'skipped' } : c)),
      };
      callbacks.onAssistantUpdate(cancelled);
      return cancelled;
    }
    throw err;
  }

  const finalMsg: ThreadMessage = {
    ...current,
    provisional: false,
    provisionalProvider: undefined,
    content: current.provisional ? '' : current.content,
    streaming: false,
    contributions: current.contributions?.map((c) => (c.status === 'thinking' ? { ...c, status: 'skipped' } : c)),
  };
  callbacks.onAssistantUpdate(finalMsg);
  return finalMsg;
}
