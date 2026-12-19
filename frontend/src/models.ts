import type { ProviderId } from './types';
import type { ComposerConfig, ExecutionModeV2, ModelOption, ProviderSelection, ReasoningEffort } from './v2Types';

export const EFFORT_LEVELS: readonly ReasoningEffort[] = ['low', 'medium', 'high', 'xhigh', 'max'];

export const EXECUTION_MODES: Array<{ id: ExecutionModeV2; label: string; short: string; description: string }> = [
  { id: 'council', label: 'Combined (Council)', short: 'Combined', description: 'All enabled AIs collaborate and synthesize one unified response.' },
  { id: 'parallel_split', label: '3-Way Split', short: '3-Way Split', description: 'Split independent subtasks across Claude, Antigravity, and Codex.' },
  { id: 'failover', label: 'Auto Failover', short: 'Auto Failover', description: 'Route to primary healthy provider; fail over down the chain on outage.' },
  { id: 'single', label: 'Single AI', short: 'Single AI', description: 'Send directly to one selected primary provider.' },
];

/** Fallback catalog used ONLY when GET /api/models is unavailable. Marked verified: false honestly. */
export const DEFAULT_MODELS: ModelOption[] = [
  { id: 'opus-5.5', label: 'Opus 5.5', provider: 'claude', efforts: [...EFFORT_LEVELS], defaultEffort: 'high', source: 'fallback', verified: false },
  { id: 'sonnet-5.5', label: 'Sonnet 5.5', provider: 'claude', efforts: [...EFFORT_LEVELS], defaultEffort: 'medium', source: 'fallback', verified: false },
  { id: 'fable-5.2', label: 'Fable 5.2', provider: 'claude', efforts: [...EFFORT_LEVELS], defaultEffort: 'low', source: 'fallback', verified: false },
  { id: 'gpt-6.3-astra', label: 'GPT-6.3 Astra', provider: 'codex', efforts: [...EFFORT_LEVELS], defaultEffort: 'high', source: 'fallback', verified: false },
  { id: 'gpt-6.2-sol', label: 'GPT-6.2 Sol', provider: 'codex', efforts: [...EFFORT_LEVELS], defaultEffort: 'medium', source: 'fallback', verified: false },
  { id: 'gemini-4-neon', label: 'Gemini 4 Neon', provider: 'antigravity', efforts: [...EFFORT_LEVELS], defaultEffort: 'high', source: 'fallback', verified: false },
  { id: 'gemini-helium', label: 'Gemini Helium', provider: 'antigravity', efforts: [...EFFORT_LEVELS], defaultEffort: 'high', source: 'fallback', verified: false },
];

export function modelsForProvider(catalog: ModelOption[], provider: ProviderId): ModelOption[] {
  const list = catalog.filter((m) => m.provider === provider);
  return list.length ? list : DEFAULT_MODELS.filter((m) => m.provider === provider);
}

export function modelLabel(catalog: ModelOption[], id: string): string {
  return catalog.find((m) => m.id === id)?.label ?? id;
}

export type IntelligencePreset = 'fast' | 'balanced' | 'max_intelligence';

export const PRESETS: Record<IntelligencePreset, { label: string; description: string; models: Record<ProviderId, ProviderSelection> }> = {
  fast: {
    label: 'Fast',
    description: 'Low-latency models & light reasoning',
    models: {
      claude: { enabled: true, model: 'fable-5.2', effort: 'low' },
      antigravity: { enabled: true, model: 'gemini-helium', effort: 'low' },
      codex: { enabled: true, model: 'gpt-6.2-sol', effort: 'low' },
    },
  },
  balanced: {
    label: 'Balanced',
    description: 'Daily coding quality & steady speed',
    models: {
      claude: { enabled: true, model: 'sonnet-5.5', effort: 'medium' },
      antigravity: { enabled: true, model: 'gemini-helium', effort: 'high' },
      codex: { enabled: true, model: 'gpt-6.2-sol', effort: 'medium' },
    },
  },
  max_intelligence: {
    label: 'Max Intelligence',
    description: 'Flagship models & maximum reasoning',
    models: {
      claude: { enabled: true, model: 'opus-5.5', effort: 'max' },
      antigravity: { enabled: true, model: 'gemini-4-neon', effort: 'xhigh' },
      codex: { enabled: true, model: 'gpt-6.3-astra', effort: 'xhigh' },
    },
  },
};

export const DEFAULT_COMPOSER_CONFIG: ComposerConfig = {
  mode: 'council',
  primary: 'claude',
  preset: 'balanced',
  providers: {
    claude: { enabled: true, model: 'sonnet-5.5', effort: 'medium' },
    antigravity: { enabled: true, model: 'gemini-helium', effort: 'high' },
    codex: { enabled: true, model: 'gpt-6.2-sol', effort: 'medium' },
  },
};

export const CUSTOM_MODEL_RE = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}$/;

export const PROVIDER_DISPLAY: Record<ProviderId, string> = {
  claude: 'Claude',
  antigravity: 'Antigravity',
  codex: 'Codex',
};

export function providerDisplay(id: ProviderId): string {
  return PROVIDER_DISPLAY[id];
}
