export type ProviderId = 'claude' | 'codex' | 'antigravity';

export interface ProviderStatus {
  id: ProviderId;
  state: string;
  installed: boolean;
  authentication: string;
  version: string;
  quota: string;
  billing: string;
  paused: boolean;
  cooldown_until: string | null;
  last_error: string | null;
  last_checked_at: string | null;
  observed_runs?: number;
  observed_failures?: number;
  observed_duration_ms?: number;
  quota_remaining_pct?: number | null;
  reset_at?: string | null;
  rate_limit_state?: string;
  confidence?: string;
  source?: string;
  recovery_stage?: number;
}

export interface NexusStatus {
  schema_version: number;
  service: string;
  timestamp_utc: string;
  source: string;
  dispatch_ready: boolean;
  dispatch_reason: string;
  paid_api_fallback: boolean;
  pause_all: boolean;
  emergency_stop: boolean;
  pending_approvals: number;
  task_counts: {
    total: number;
    done: number;
    running: number;
    queued: number;
    blocked: number;
  };
  providers: ProviderStatus[];
}

export interface ProjectRecord {
  id: string;
  name: string;
  repo_path: string;
  default_branch: string;
  created_at: string;
}

export interface TaskRecord {
  id: string;
  project_id: string;
  provider: ProviderId;
  objective: string;
  status: string;
  dependencies: string[];
  priority: number;
  allowed_paths: string[];
  excluded_paths: string[];
  base_sha: string | null;
  branch: string | null;
  worktree: string | null;
  retries: number;
  max_retries: number;
  routing_reason: string;
  verification_status: string;
  duration_ms: number;
  failover_count: number;
  updated_at: string;
  created_at: string;
}

export interface NexusEvent {
  id: number;
  ts: string;
  project_id: string | null;
  task_id: string | null;
  provider: ProviderId | null;
  severity: string;
  event_type: string;
  message: string;
  metadata: Record<string, unknown>;
}

export interface ReviewRecord {
  id: string;
  task_id: string;
  reviewing_provider: ProviderId;
  severity: string;
  location: string;
  evidence: string;
  remediation: string;
  status: string;
  created_at: string;
  decided_at: string | null;
}

export interface MemoryRecord {
  id: string;
  project_id: string;
  category: string;
  title: string;
  content: string;
  source: string;
  created_at: string;
}

export interface ApprovalRecord {
  id: string;
  action: string;
  target: string;
  reason: string;
  status: string;
  requested_by: string;
  created_at: string;
  decided_at: string | null;
}

export interface NexusSettings {
  routing_mode: string;
  auto_failover?: boolean;
  quota_warning_pct?: number;
  quota_critical_pct?: number;
  max_workers_per_provider: number;
  retry_limit: number;
  cooldown_seconds: number;
  deadline_seconds: number;
  review_policy: string;
  paid_api_fallback: boolean;
  pause_all: boolean;
  emergency_stop: boolean;
}

export interface HandoffRecord {
  id: string;
  project_id: string;
  task_id: string;
  previous_provider: string;
  new_provider: string | null;
  failover_reason: string;
  status: string;
  base_sha: string | null;
  checkpoint_id: string | null;
  modified_files: string[];
  git_diff: string;
  completed_work: string;
  remaining_work: string;
  test_results: string;
  known_errors: string;
  acceptance_criteria: string[];
  context_packet: Record<string, unknown>;
  created_at: string;
}

export interface RoleRecord {
  role: string;
  provider: string | null;
  reason: string;
  assigned_at: string;
}

export interface FailoverOverview {
  auto_failover: boolean;
  routing_mode: string;
  quota_warning_pct: number;
  quota_critical_pct: number;
  cooldown_seconds: number;
  retry_limit: number;
  providers: ProviderStatus[];
  roles: RoleRecord[];
  handoffs: HandoffRecord[];
  checkpoints: Array<Record<string, unknown>>;
  events: NexusEvent[];
}

export interface GitStatus {
  available: boolean;
  repo_path: string;
  branch?: string;
  head_sha?: string;
  branches?: Array<{ name: string; sha: string; protected: boolean }>;
  worktrees?: Array<Record<string, string>>;
  commits?: Array<{ sha: string; author: string; date: string; subject: string }>;
  changed_files?: string[];
  conflicts?: string[];
  diff?: string;
  read_only?: boolean;
  reason?: string;
}

export interface AnalyticsData {
  measured: boolean;
  total_tasks: number;
  by_provider: Record<string, number>;
  by_status: Record<string, number>;
  total_duration_ms: number;
  total_retries: number;
  total_failovers: number;
  providers: Array<{
    id: ProviderId;
    quota: string;
    billing: string;
    observed_runs: number;
    observed_failures: number;
    observed_duration_ms: number;
  }>;
  note: string;
}

export interface AuditEntry {
  id: number;
  ts: string;
  actor: string;
  action: string;
  target: string;
  detail: string;
}

export interface IsolationReport {
  ok?: boolean;
  dispatch_ready?: boolean;
  dispatch_reason?: string;
  foreign_appcontainer_aces?: string[];
  child_checks?: Record<string, unknown>;
  grandchild_cmd_denied?: boolean;
  markers?: Record<string, boolean>;
  provider_auth_inside_container?: string;
  production_dispatch_ready?: boolean;
  note?: string;
}
