import type { HandoffRecord, ProjectManifest, ProviderId, ProviderStatus, TaskRecord } from '../types';

export function provider(id: ProviderId, over: Partial<ProviderStatus> = {}): ProviderStatus {
  return {
    id,
    state: 'available',
    installed: true,
    authentication: 'signed_in',
    version: '1.0.0',
    quota: 'unknown',
    billing: 'unknown',
    paused: false,
    cooldown_until: null,
    last_error: null,
    last_checked_at: null,
    ...over,
  };
}

export const allProviders = (over: Partial<Record<ProviderId, Partial<ProviderStatus>>> = {}): ProviderStatus[] =>
  (['claude', 'antigravity', 'codex'] as ProviderId[]).map((id) => provider(id, over[id]));

export function task(id: string, prov: ProviderId, status = 'planned', over: Partial<TaskRecord> = {}): TaskRecord {
  return {
    id,
    project_id: 'finos-core',
    provider: prov,
    objective: `objective of ${id}`,
    status,
    dependencies: [],
    priority: 50,
    allowed_paths: ['src/'],
    excluded_paths: [],
    base_sha: null,
    branch: null,
    worktree: null,
    retries: 0,
    max_retries: 2,
    routing_reason: '',
    verification_status: 'not_run',
    duration_ms: 0,
    failover_count: 0,
    updated_at: '2026-12-19T12:00:00Z',
    created_at: '2026-12-19T12:00:00Z',
    ...over,
  };
}

export function handoff(from: string, to: string | null, createdAt: string): HandoffRecord {
  return {
    id: `hof-${from}-${to}`,
    project_id: 'finos-core',
    task_id: 't1',
    previous_provider: from,
    new_provider: to,
    failover_reason: 'quota_exhausted',
    status: 'completed',
    base_sha: null,
    checkpoint_id: null,
    modified_files: [],
    git_diff: '',
    completed_work: '',
    remaining_work: '',
    test_results: 'not_run',
    known_errors: '',
    acceptance_criteria: [],
    context_packet: {},
    created_at: createdAt,
  };
}

export function manifest(name: string, over: Partial<ProjectManifest> = {}): ProjectManifest {
  return {
    project_id: name.toLowerCase(),
    name,
    root_path: `C:\\Users\\developer\\Documents\\Codex\\${name}`,
    origin_source: 'codex',
    git_branch: 'main',
    git_remote: null,
    is_dirty: false,
    detected_stack: ['node', 'react'],
    summary: '',
    worktrees: [],
    last_modified: '2026-12-19T12:00:00Z',
    last_active_provider: null,
    recent_tasks: [],
    is_self: false,
    markers: ['package.json'],
    ...over,
  };
}
