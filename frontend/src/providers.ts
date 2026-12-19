import type { ProviderId } from './types';

/** Default failover order; the backend (`provider_order` setting) is authoritative at runtime. */
export const PROVIDER_IDS: readonly ProviderId[] = ['claude', 'antigravity', 'codex'];

/* Class names are written out in full so Tailwind can see them. */
export const PROVIDER_TEXT: Record<ProviderId, string> = {
  claude: 'text-claude',
  antigravity: 'text-antigravity',
  codex: 'text-codex',
};
export const PROVIDER_BORDER_TOP: Record<ProviderId, string> = {
  claude: 'border-t-claude',
  antigravity: 'border-t-antigravity',
  codex: 'border-t-codex',
};
export const PROVIDER_BADGE: Record<ProviderId, string> = {
  claude: 'border-claude/40 bg-claude/10 text-claude',
  antigravity: 'border-antigravity/40 bg-antigravity/10 text-antigravity',
  codex: 'border-codex/40 bg-codex/10 text-codex',
};
export const PROVIDER_DOT: Record<ProviderId, string> = {
  claude: 'bg-claude',
  antigravity: 'bg-antigravity',
  codex: 'bg-codex',
};
export const PROVIDER_HEX: Record<ProviderId, string> = {
  claude: '#E08A5E',
  antigravity: '#38BDF8',
  codex: '#34D399',
};
export const PROVIDER_AUTH_COMMAND: Record<ProviderId, string> = {
  claude: 'claude auth login',
  antigravity: 'agy.exe login --no-browser',
  codex: 'codex login --device-auth',
};
export const COORDINATOR_HEX = '#A1A1AA';

export function isProviderId(value: string | null | undefined): value is ProviderId {
  return !!value && (PROVIDER_IDS as readonly string[]).includes(value);
}

export function providerText(id: string | null | undefined): string {
  return isProviderId(id) ? PROVIDER_TEXT[id] : 'text-zinc-400';
}

export function providerBadge(id: string | null | undefined): string {
  return isProviderId(id) ? PROVIDER_BADGE[id] : 'border-surface-border bg-surface-2 text-zinc-400';
}

export function providerHex(id: string | null | undefined): string {
  return isProviderId(id) ? PROVIDER_HEX[id] : COORDINATOR_HEX;
}

/** The next provider in the cycle after `current` (used for one-click manual reassignment). */
export function nextProvider(current: string): ProviderId {
  const idx = PROVIDER_IDS.findIndex((p) => p === current);
  return PROVIDER_IDS[(idx + 1) % PROVIDER_IDS.length];
}

/** Providers that can currently take work, mirroring the backend eligibility rule. */
export function isEligible(p: { state: string; paused: boolean; installed: boolean }): boolean {
  if (p.paused) return false;
  if (!p.installed && p.state === 'unknown') return false;
  return !['quota_exhausted', 'auth_required', 'permission_blocked', 'offline'].includes(p.state);
}

export type ExecutionMode = '3-Way Split' | 'Failover' | 'Single' | 'Halted';

/** Execution mode derived strictly from live backend provider state (never assumed). */
export function executionMode(providers: Array<{ state: string; paused: boolean; installed: boolean }>): ExecutionMode {
  const n = providers.filter(isEligible).length;
  if (n >= 3) return '3-Way Split';
  if (n === 2) return 'Failover';
  if (n === 1) return 'Single';
  return 'Halted';
}
