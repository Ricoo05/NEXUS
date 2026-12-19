import type { ProviderId } from './types';
import type { ComposerConfig, ExecutionModeV2, ModelOption, ProviderSelection, ReasoningEffort } from './v2Types';

export const EFFORT_LEVELS: readonly ReasoningEffort[] = ['low', 'medium', 'high', 'xhigh', 'max'];

export const EXECUTION_MODES: Array<{ id: ExecutionModeV2; label: string; short: string; description: string }> = [
  { id: 'auto', label: 'Adaptive (Auto)', short: 'Auto', description: 'NEXUS picks single, failover, council or split and tunes effort per task, then merges answers by consensus.' },
  { id: 'council', label: 'Combined (Council)', short: 'Combined', description: 'All enabled AIs collaborate and synthesize one unified response.' },
  { id: 'parallel_split', label: '3-Way Split', short: '3-Way Split', description: 'Split independent subtasks across Claude, Antigravity, and Codex.' },
  { id: 'failover', label: 'Auto Failover', short: 'Auto Failover', description: 'Route to primary healthy provider; fail over down the chain on outage.' },
  { id: 'single', label: 'Single AI', short: 'Single AI', description: 'Send directly to one selected primary provider.' },
];

/** Fallback catalog used ONLY when GET /api/models is unavailable. */
export const DEFAULT_MODELS: ModelOption[] = [
  { id: 'sonnet', label: 'Sonnet 5.5', provider: 'claude', efforts: [...EFFORT_LEVELS], defaultEffort: 'high', source: 'fallback', verified: true },
  { id: 'opus', label: 'Opus 5.5', provider: 'claude', efforts: [...EFFORT_LEVELS], defaultEffort: 'high', source: 'fallback', verified: false },
  { id: 'fable', label: 'Fable 5.2', provider: 'claude', efforts: [...EFFORT_LEVELS], defaultEffort: 'high', source: 'fallback', verified: false },
  { id: 'haiku', label: 'Haiku 5.5', provider: 'claude', efforts: [...EFFORT_LEVELS], defaultEffort: 'low', source: 'fallback', verified: false },
  { id: 'gpt-6.3-astra', label: 'GPT-6.3 Astra', provider: 'codex', efforts: ['low', 'medium', 'high', 'xhigh'], defaultEffort: 'high', source: 'fallback', verified: false },
  { id: 'gpt-6.2-sol', label: 'GPT-6.2 Sol', provider: 'codex', efforts: ['low', 'medium', 'high', 'xhigh'], defaultEffort: 'medium', source: 'fallback', verified: false },
  { id: 'gpt-6-luna', label: 'GPT-6 Luna', provider: 'codex', efforts: ['low', 'medium', 'high', 'xhigh'], defaultEffort: 'low', source: 'fallback', verified: false },
  { id: 'gemini-helium-low', label: 'Gemini Helium (Low)', provider: 'antigravity', efforts: ['low'], defaultEffort: 'low', source: 'fallback', verified: true },
  { id: 'gemini-helium-medium', label: 'Gemini Helium (Medium)', provider: 'antigravity', efforts: ['medium'], defaultEffort: 'medium', source: 'fallback', verified: true },
  { id: 'gemini-helium-high', label: 'Gemini Helium (High)', provider: 'antigravity', efforts: ['high'], defaultEffort: 'high', source: 'fallback', verified: true },
  { id: 'gemini-helium-xhigh', label: 'Gemini Helium (XHigh)', provider: 'antigravity', efforts: ['xhigh'], defaultEffort: 'xhigh', source: 'fallback', verified: true },
  { id: 'gemini-4-hydrogen-low', label: 'Gemini Hydrogen (Low)', provider: 'antigravity', efforts: ['low'], defaultEffort: 'low', source: 'fallback', verified: true },
  { id: 'gemini-4-hydrogen-medium', label: 'Gemini Hydrogen (Medium)', provider: 'antigravity', efforts: ['medium'], defaultEffort: 'medium', source: 'fallback', verified: true },
  { id: 'gemini-4-hydrogen-high', label: 'Gemini Hydrogen (High)', provider: 'antigravity', efforts: ['high'], defaultEffort: 'high', source: 'fallback', verified: true },
  { id: 'gemini-4-hydrogen-xhigh', label: 'Gemini Hydrogen (XHigh)', provider: 'antigravity', efforts: ['xhigh'], defaultEffort: 'xhigh', source: 'fallback', verified: true },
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
      claude: { enabled: true, model: 'sonnet', effort: 'low' },
      antigravity: { enabled: true, model: 'gemini-helium-low', effort: 'low' },
      codex: { enabled: true, model: 'gpt-6-luna', effort: 'low' },
    },
  },
  balanced: {
    label: 'Balanced',
    description: 'Daily coding quality & steady speed',
    models: {
      claude: { enabled: true, model: 'sonnet', effort: 'high' },
      antigravity: { enabled: true, model: 'gemini-helium-medium', effort: 'medium' },
      codex: { enabled: true, model: 'gpt-6.2-sol', effort: 'medium' },
    },
  },
  max_intelligence: {
    label: 'Max Intelligence',
    description: 'Flagship models & maximum reasoning',
    models: {
      claude: { enabled: true, model: 'opus', effort: 'xhigh' },
      antigravity: { enabled: true, model: 'gemini-4-hydrogen-xhigh', effort: 'xhigh' },
      codex: { enabled: true, model: 'gpt-6.3-astra', effort: 'xhigh' },
    },
  },
};

export const DEFAULT_COMPOSER_CONFIG: ComposerConfig = {
  mode: 'council',
  primary: 'claude',
  preset: 'balanced',
  providers: {
    claude: { enabled: true, model: 'sonnet', effort: 'high' },
    antigravity: { enabled: true, model: 'gemini-helium-medium', effort: 'medium' },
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
