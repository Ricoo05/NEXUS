import { describe, expect, it } from 'vitest';
import { PROVIDER_IDS, nextProvider, providerHex, providerText } from './providers';

describe('provider helpers', () => {
  it('lists all three providers in default failover order', () => {
    expect(PROVIDER_IDS).toEqual(['claude', 'antigravity', 'codex']);
  });
  it('cycles reassignment targets and never returns the current provider', () => {
    for (const p of PROVIDER_IDS) expect(nextProvider(p)).not.toBe(p);
    expect(nextProvider('codex')).toBe('claude');
  });
  it('colors known providers and falls back for unassigned', () => {
    expect(providerText('claude')).toBe('text-claude');
    expect(providerText(null)).toBe('text-amber-400');
    expect(providerHex('claude')).toBe('#d97757');
  });
});
