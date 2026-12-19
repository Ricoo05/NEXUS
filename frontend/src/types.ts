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
  projects_indexed?: number;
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
  fresh_chat_per_topic?: boolean;
  pause_all: boolean;
  emergency_stop: boolean;
  provider_order?: string[];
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

/** Whitelisted, non-secret fields from `python -m nexus.auth_setup <provider> --check`. */
export interface AuthCheckReport {
  provider: ProviderId;
  authentication: string;
  profile_name?: string;
  appcontainer_sid?: string;
  profile_dir?: string;
  exit_code?: number;
  timed_out?: boolean;
  credentials_copied?: boolean;
  paid_api_env_stripped?: boolean;
  installed?: boolean;
  config_directory?: string;
  login_expires_at?: string;
  auth_method?: string;
  error?: string;
  checked_at?: string;
}

export interface DryRunPlan {
  dry_run: true;
  mutations: 0;
  provider_id: ProviderId;
  assumed_state: string;
  routing_mode: string;
  failover_order: ProviderId[];
  eligible_after: ProviderId[];
  task_plan: Array<{ task_id: string; status: string; outcome: string; target_provider: ProviderId | null; reason: string }>;
  role_plan: Array<{ role: string; from: string | null; to: string | null }>;
}

export type Origin = 'codex' | 'antigravity' | 'claude' | 'local';

export interface WorktreeInfo {
  path: string;
  branch: string | null;
  is_main: boolean;
  exists: boolean;
}

export interface ProjectManifest {
  project_id: string;
  name: string;
  root_path: string;
  origin_source: Origin;
  git_branch: string | null;
  git_remote: string | null;
  is_dirty: boolean | null;
  detected_stack: string[];
  summary: string;
  worktrees: WorktreeInfo[];
  last_modified: string | null;
  last_active_provider: string | null;
  recent_tasks: Array<{ id: string; provider: string; status: string; objective: string }>;
  is_self: boolean;
  markers: string[];
}

export interface WorkspaceRoot {
  path: string;
  origin: Origin;
  source: 'default' | 'env' | 'user';
  enabled: boolean;
  exists: boolean;
  last_scanned_at: string | null;
}

export interface ProjectIndex {
  projects: ProjectManifest[];
  total: number;
  roots: WorkspaceRoot[];
  last_scanned_at: string | null;
}

export interface RescanReport {
  roots: Array<{ path: string; origin: Origin; found: number; status: string; truncated: boolean }>;
  total_projects: number;
  duration_ms: number;
}

export interface SyncResult {
  project_id: string;
  dry_run: boolean;
  agents_md_limit_bytes: number;
  files: Array<{ file: string; action: string; reason?: string; bytes?: number }>;
  changed: string[];
}
