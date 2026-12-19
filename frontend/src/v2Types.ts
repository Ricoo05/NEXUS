import type { ProviderId } from './types';

export type ReasoningEffort = 'low' | 'medium' | 'high' | 'xhigh' | 'max';

/** Exact modes from .nexus/collab/CONTRACT.md (v1). */
export type ExecutionModeV2 = 'auto' | 'council' | 'parallel_split' | 'failover' | 'single';

export type PresetKey = 'fast' | 'balanced' | 'max_intelligence' | 'custom';

export type ProviderExecutionMode = 'local_cli' | 'byok_api';

export interface ModelOption {
  id: string;
  label: string;
  provider: ProviderId;
  efforts: ReasoningEffort[];
  defaultEffort?: ReasoningEffort;
  source?: string;
  verified?: boolean;
  available?: boolean;
}

export interface ProviderModelCatalog {
  execution_mode: ProviderExecutionMode;
  default_model: string;
  models: ModelOption[];
  custom_model_allowed: boolean;
  flags?: { model?: string; effort?: string; verified?: boolean };
  health?: {
    installed: boolean;
    authentication: string;
    state: string;
    quota: string;
    billing: string;
  };
}

export interface ProviderSelection {
  enabled: boolean;
  model: string;
  effort: ReasoningEffort;
}

export interface ComposerConfig {
  mode: ExecutionModeV2;
  primary: ProviderId;
  preset: PresetKey;
  providers: Record<ProviderId, ProviderSelection>;
}

export interface FileDiffPart {
  provider?: ProviderId;
  part_id?: string;
  branch?: string;
  worktree?: string;
  files: string[];
  diff_ref?: string;
}

export interface FileDiffCard {
  path: string;
  additions: number;
  deletions: number;
  diff: string;
  provider?: ProviderId;
  branch?: string;
}

export interface ProviderContribution {
  provider: ProviderId;
  model: string;
  effort: ReasoningEffort;
  role?: string;
  status: 'thinking' | 'done' | 'error' | 'skipped';
  content: string;
  reasoningSummary?: string | null;
  errorCode?: string | null;
  latencyMs?: number;
  error?: string;
  diffRef?: string | null;
}

export interface FailoverHop {
  from: string;
  to: string;
  reason: string;
  checkpoint_id?: string;
  at?: string;
}

export interface MessageRouting {
  requested: string;
  resolved: ExecutionModeV2 | string;
  reason: string;
  order?: string[];
  effort_adjustments?: Record<string, string>;
}

export interface SynthesisConsensus {
  score: number;
  level: string;
  central?: string | null;
  outliers?: string[];
  centrality?: Record<string, number>;
}

export interface TopicMetadata {
  shift: boolean;
  score: number;
  reason: string;
  fresh_context: boolean;
  new_thread_suggested?: boolean;
}

export interface TopicCheckResult {
  shift: boolean;
  score: number;
  reason: string;
  enabled: boolean;
  project_id?: string;
}

export interface ThreadMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  createdAt: string;
  mode?: ExecutionModeV2;
  preset?: PresetKey;
  projectId?: string;
  simulated?: boolean;
  contributions?: ProviderContribution[];
  synthesisBasis?: string[];
  routing?: MessageRouting;
  consensus?: SynthesisConsensus;
  hedged?: boolean;
  hedge?: { from: string; to: string; afterMs: number };
  topic?: TopicMetadata;
  synthesizer?: string | null;
  skippedSynthesis?: string | null;
  degradedSynthesis?: string | null;
  failover?: FailoverHop[];
  diffs?: FileDiffCard[];
  diffSummary?: string;
  source?: 'live_api' | 'plan_fallback';
  dispatchBlockedReason?: string;
  streaming?: boolean;
  provisional?: boolean;
  provisionalProvider?: string;
  synthesisStarted?: boolean;
  startedAtMs?: number;
  errorText?: string;
}

export interface ThreadRecord {
  id: string;
  title: string;
  projectId: string;
  mode: ExecutionModeV2;
  createdAt: string;
  updatedAt: string;
  messageCount?: number;
  messages: ThreadMessage[];
  source?: 'live_api' | 'local';
}

export interface ModelCatalogResponse {
  models: ModelOption[];
  executionModes: Record<ProviderId, ProviderExecutionMode>;
  customAllowed: Record<ProviderId, boolean>;
  presets: Partial<Record<'fast' | 'balanced' | 'max_intelligence', Record<ProviderId, ProviderSelection>>>;
  source: 'live_api' | 'default_catalog';
}
