import type {
  AnalyticsData,
  ApprovalRecord,
  AuditEntry,
  AuthCheckReport,
  DryRunPlan,
  FailoverOverview,
  GitStatus,
  IsolationReport,
  MemoryRecord,
  NexusEvent,
  NexusSettings,
  NexusStatus,
  ProjectIndex,
  ProjectRecord,
  ProviderId,
  ProviderStatus,
  RescanReport,
  ReviewRecord,
  SyncResult,
  TaskRecord,
  WorkspaceRoot,
} from './types';

/** Same-origin in the browser and Edge App Mode; the Tauri webview has its own origin so it talks to loopback. */
export const API_BASE: string =
  typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window ? 'http://127.0.0.1:8765' : '';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers ?? {}),
    },
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data.detail) detail = data.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  getHealth: () => request<{ status: string; projects_indexed: number }>('/health'),
  getExamCatalog: (projectId: string) =>
    request<{ available: boolean; url?: string }>(`/api/exams/catalog?project_id=${encodeURIComponent(projectId)}`),
  getProjectIndex: (q?: string) =>
    request<ProjectIndex>(`/api/projects${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  rescanProjects: () => request<RescanReport>('/api/projects/rescan', { method: 'POST', body: JSON.stringify({}) }),
  getWorkspaceRoots: () => request<{ roots: WorkspaceRoot[] }>('/api/projects/roots'),
  changeWorkspaceRoot: (action: 'add' | 'remove', path: string, origin?: string) =>
    request<{ roots: WorkspaceRoot[] }>('/api/projects/roots', { method: 'POST', body: JSON.stringify({ action, path, origin }) }),
  getProjectContext: (id: string) => request<Record<string, unknown>>(`/api/projects/${encodeURIComponent(id)}/context`),
  syncProjectContext: (id: string, dry_run: boolean) =>
    request<SyncResult>(`/api/projects/${encodeURIComponent(id)}/sync-context`, { method: 'POST', body: JSON.stringify({ dry_run }) }),
  getStatus: () => request<NexusStatus>('/api/v1/status'),
  getProjects: () => request<{ projects: ProjectRecord[] }>('/api/v1/projects'),
  createProject: (body: { id: string; name: string; repo_path: string; default_branch: string }) =>
    request<ProjectRecord>('/api/v1/projects', { method: 'POST', body: JSON.stringify(body) }),
  submitPlan: (project_id: string, prompt: string) =>
    request<{ dispatch_ready: boolean; dispatch_reason: string; tasks: TaskRecord[] }>('/api/v1/plans/submit', {
      method: 'POST',
      body: JSON.stringify({ project_id, prompt }),
    }),
  getTasks: (projectId?: string) =>
    request<{ tasks: TaskRecord[] }>(projectId ? `/api/v1/tasks?project_id=${encodeURIComponent(projectId)}` : '/api/v1/tasks'),
  cancelTask: (id: string) => request<TaskRecord>(`/api/v1/tasks/${encodeURIComponent(id)}/cancel`, { method: 'POST' }),
  reassignTask: (id: string, provider: ProviderId, reason: string) =>
    request<TaskRecord>(`/api/v1/tasks/${encodeURIComponent(id)}/reassign`, {
      method: 'POST',
      body: JSON.stringify({ provider, reason }),
    }),
  getProviders: (refresh = false) =>
    request<{ providers: ProviderStatus[] }>(`/api/v1/providers${refresh ? '?refresh=true' : ''}`),
  pauseProvider: (id: ProviderId) => request<ProviderStatus>(`/api/v1/providers/${id}/pause`, { method: 'POST' }),
  resumeProvider: (id: ProviderId) => request<ProviderStatus>(`/api/v1/providers/${id}/resume`, { method: 'POST' }),
  getEvents: (afterId = 0) => request<{ events: NexusEvent[] }>(`/api/v1/events?after_id=${afterId}&limit=200`),
  getGitStatus: (projectId?: string) =>
    request<GitStatus>(projectId ? `/api/v1/git/status?project_id=${encodeURIComponent(projectId)}` : '/api/v1/git/status'),
  getReviews: () => request<{ reviews: ReviewRecord[] }>('/api/v1/reviews'),
  createReview: (body: {
    task_id: string;
    reviewing_provider: ProviderId;
    severity: string;
    location: string;
    evidence: string;
    remediation: string;
  }) => request<ReviewRecord>('/api/v1/reviews', { method: 'POST', body: JSON.stringify(body) }),
  decideReview: (id: string, status: string) =>
    request<ReviewRecord>(`/api/v1/reviews/${encodeURIComponent(id)}/decide`, {
      method: 'POST',
      body: JSON.stringify({ status }),
    }),
  getMemory: (q?: string) =>
    request<{ items: MemoryRecord[] }>(q ? `/api/v1/memory?q=${encodeURIComponent(q)}` : '/api/v1/memory'),
  createMemory: (body: { project_id: string; category: string; title: string; content: string }) =>
    request<MemoryRecord>('/api/v1/memory', { method: 'POST', body: JSON.stringify(body) }),
  getApprovals: () => request<{ approvals: ApprovalRecord[] }>('/api/v1/approvals'),
  decideApproval: (id: string, decision: 'approved' | 'denied') =>
    request<ApprovalRecord>(`/api/v1/approvals/${encodeURIComponent(id)}/decide`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }),
  getSettings: () =>
    request<{ settings: NexusSettings; routing_modes: string[]; effective_provider_order?: ProviderId[] }>('/api/v1/settings'),
  updateSettings: (updates: Partial<NexusSettings>) =>
    request<{ settings: NexusSettings }>('/api/v1/settings', { method: 'PUT', body: JSON.stringify(updates) }),
  pauseAll: () => request<{ dispatch_ready: boolean; dispatch_reason: string }>('/api/v1/control/pause', { method: 'POST' }),
  resumeAll: () => request<{ dispatch_ready: boolean; dispatch_reason: string }>('/api/v1/control/resume', { method: 'POST' }),
  emergencyStop: () =>
    request<{ dispatch_ready: boolean; dispatch_reason: string }>('/api/v1/control/emergency-stop', { method: 'POST' }),
  getAnalytics: () => request<AnalyticsData>('/api/v1/analytics'),
  getAudit: () => request<{ entries: AuditEntry[] }>('/api/v1/audit'),
  getIsolationStatus: (runProbe = false) =>
    request<IsolationReport>(`/api/v1/isolation/status${runProbe ? '?run_probe=true' : ''}`),
  getFailoverOverview: () => request<FailoverOverview>('/api/v1/failover/overview'),
  transferTask: (task_id: string, target_provider: ProviderId, reason: string) =>
    request<Record<string, unknown>>('/api/v1/failover/transfer', {
      method: 'POST',
      body: JSON.stringify({ task_id, target_provider, reason }),
    }),
  reportOutage: (body: {
    provider_id: ProviderId;
    state: string;
    reason: string;
    confidence: string;
    source: string;
  }) =>
    request<Record<string, unknown>>('/api/v1/failover/report-outage', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  getAuthReports: () => request<{ reports: Record<string, AuthCheckReport> }>('/api/v1/providers/auth-reports'),
  runAuthCheck: () => request<{ reports: Record<string, AuthCheckReport> }>('/api/v1/providers/auth-check', { method: 'POST' }),
  dryRunFailover: (provider_id: ProviderId) =>
    request<DryRunPlan>('/api/v1/failover/dry-run', { method: 'POST', body: JSON.stringify({ provider_id }) }),
  recoverProvider: (id: ProviderId, force = false) =>
    request<{ recovered: boolean; stage?: string; reason?: string }>(`/api/v1/failover/recover/${id}${force ? '?force=true' : ''}`, {
      method: 'POST',
    }),
};
