import { describe, expect, it } from 'vitest';
import { PROVIDER_IDS, executionMode, nextProvider, providerHex, providerText } from './providers';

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
    expect(providerText(null)).toBe('text-zinc-400');
    expect(providerHex('claude')).toBe('#E08A5E');
    expect(providerHex('antigravity')).toBe('#38BDF8');
    expect(providerHex('codex')).toBe('#34D399');
  });

  it('derives the execution mode from live provider eligibility only', () => {
    const up = { state: 'available', paused: false, installed: true };
    const down = { state: 'quota_exhausted', paused: false, installed: true };
    const unverified = { state: 'unknown', paused: false, installed: false };
    expect(executionMode([up, up, up])).toBe('3-Way Split');
    expect(executionMode([up, up, down])).toBe('Failover');
    expect(executionMode([up, down, unverified])).toBe('Single');
    expect(executionMode([down, down, { ...up, paused: true }])).toBe('Halted');
  });
});
