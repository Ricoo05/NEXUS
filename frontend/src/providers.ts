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
export const PROVIDER_HEX: Record<ProviderId, string> = {
  claude: '#d97757',
  antigravity: '#4285f4',
  codex: '#10a37f',
};
export const PROVIDER_AUTH_COMMAND: Record<ProviderId, string> = {
  claude: 'claude auth login',
  antigravity: 'agy.exe login --no-browser',
  codex: 'codex login --device-auth',
};

export function isProviderId(value: string | null | undefined): value is ProviderId {
  return !!value && (PROVIDER_IDS as readonly string[]).includes(value);
}

export function providerText(id: string | null | undefined): string {
  return isProviderId(id) ? PROVIDER_TEXT[id] : 'text-amber-400';
}

export function providerHex(id: string | null | undefined): string {
  return isProviderId(id) ? PROVIDER_HEX[id] : '#334155';
}

/** The next provider in the cycle after `current` (used for one-click manual reassignment). */
export function nextProvider(current: string): ProviderId {
  const idx = PROVIDER_IDS.findIndex((p) => p === current);
  return PROVIDER_IDS[(idx + 1) % PROVIDER_IDS.length];
}
