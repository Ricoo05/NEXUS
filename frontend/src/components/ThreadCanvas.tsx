import { useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronRight, FileDiff, Loader2 } from 'lucide-react';
import { EXECUTION_MODES, modelLabel, providerDisplay } from '../models';
import { isProviderId } from '../providers';
import { PROVIDER_DOT } from '../providers';
import type { FileDiffCard, ModelOption, ProviderContribution, ThreadMessage } from '../v2Types';
import { MarkdownView } from './MarkdownView';

function isStragglerCut(c: ProviderContribution): boolean {
  return c.status === 'skipped' || c.errorCode === 'straggler_cut' || c.errorCode === 'hedge_lost';
}

function formatHedgeSeconds(afterMs: number): string {
  return `${(Math.max(0, afterMs) / 1000).toFixed(1).replace(/\.0$/, '')}s`;
}

function displayProviderName(id: string): string {
  return isProviderId(id) ? providerDisplay(id) : id;
}

interface Props {
  messages: ThreadMessage[];
  catalog: ModelOption[];
  activeProjectName: string;
  onUseStarter: (text: string) => void;
  onOpenDiffInDrawer: (diff: FileDiffCard) => void;
  onRetrySimulated?: (prompt: string) => void;
  onMoveToNewThread?: (promptText: string, assistantMsg: ThreadMessage) => void;
}

const STARTERS = [
  'Audit this repository for race conditions, error-handling gaps, and test coverage.',
  'Draft a clean refactoring plan split across backend, frontend, and verification.',
  'Compare architectural trade-offs and propose the simplest maintainable fix.',
];

function DiffCard({ card, onOpenDrawer }: { card: FileDiffCard; onOpenDrawer: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="my-2 overflow-hidden rounded-lg border border-nx-line2 bg-nx-panel">
      <div className="flex items-center justify-between gap-2 px-3 py-2 text-xs">
        <button
          type="button"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          className="flex min-w-0 flex-1 items-center gap-2 text-left text-zinc-200 hover:text-white"
        >
          {open ? <ChevronDown className="h-3.5 w-3.5 shrink-0 text-zinc-400" /> : <ChevronRight className="h-3.5 w-3.5 shrink-0 text-zinc-400" />}
          <FileDiff className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
          <span className="truncate font-mono text-[12px]">{card.path}</span>
          <span className="shrink-0 font-mono text-[11px] text-emerald-400">+{card.additions}</span>
          <span className="shrink-0 font-mono text-[11px] text-red-400">-{card.deletions}</span>
        </button>
        <button
          type="button"
          onClick={onOpenDrawer}
          className="shrink-0 rounded px-2 py-0.5 text-[11px] text-zinc-400 transition-colors hover:bg-white/5 hover:text-zinc-100"
        >
          Drawer
        </button>
      </div>
      {open && card.diff && (
        <pre className="max-h-72 overflow-auto border-t border-nx-line bg-nx-sunk p-3 font-mono text-[11.5px] leading-relaxed">
          {card.diff.split('\n').map((line, i) => {
            const cls = line.startsWith('+') && !line.startsWith('+++')
              ? 'bg-emerald-500/10 text-emerald-300'
              : line.startsWith('-') && !line.startsWith('---')
              ? 'bg-red-500/10 text-red-300'
              : line.startsWith('@@')
              ? 'text-sky-400'
              : 'text-zinc-400';
            return (
              <div key={i} className={`px-1 ${cls}`}>
                {line || ' '}
              </div>
            );
          })}
        </pre>
      )}
    </div>
  );
}

function CompareAccordion({ contributions, catalog }: { contributions: ProviderContribution[]; catalog: ModelOption[] }) {
  const [open, setOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<'grid' | string>('grid');
  if (contributions.length < 2) return null;

  return (
    <div className="mt-3 rounded-lg border border-nx-line2 bg-nx-panel">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between px-3.5 py-2 text-left text-[12px] text-zinc-400 transition-colors hover:text-zinc-200"
      >
        <span className="flex items-center gap-2">
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          <span>Compare {contributions.map((c) => providerDisplay(c.provider)).join(' · ')}</span>
        </span>
        <span className="font-mono text-[10.5px] text-zinc-400">{contributions.length} perspectives</span>
      </button>

      {open && (
        <div className="border-t border-nx-line p-3">
          <div className="mb-2.5 flex items-center gap-1">
            <button
              type="button"
              onClick={() => setActiveTab('grid')}
              className={`rounded-md px-2 py-1 text-[11px] transition-colors ${
                activeTab === 'grid' ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
              }`}
            >
              Side-by-side
            </button>
            {contributions.map((c) => (
              <button
                key={c.provider}
                type="button"
                onClick={() => setActiveTab(c.provider)}
                className={`inline-flex items-center gap-1.5 rounded-md px-2 py-1 text-[11px] transition-colors ${
                  activeTab === c.provider ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:text-zinc-200'
                }`}
              >
                <span className={`h-1.5 w-1.5 rounded-full ${PROVIDER_DOT[c.provider]}`} />
                {providerDisplay(c.provider)}
              </button>
            ))}
          </div>

          {activeTab === 'grid' ? (
            <div className="grid grid-cols-1 gap-2.5 md:grid-cols-3">
              {contributions.map((c) => (
                <div key={c.provider} className="min-w-0 rounded-md border border-nx-line2 bg-nx-panel p-3">
                  <div className="mb-2 flex items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 text-[12px] font-medium text-zinc-200">
                      <span className={`h-2 w-2 rounded-full ${PROVIDER_DOT[c.provider]}`} />
                      {providerDisplay(c.provider)}
                    </span>
                    <span className="truncate font-mono text-[10px] text-zinc-400">
                      {modelLabel(catalog, c.model)} · {c.effort}
                    </span>
                  </div>
                  {isStragglerCut(c) ? (
                    <div className="text-xs italic text-zinc-400">Cut to save time.</div>
                  ) : c.error || c.errorCode ? (
                    <div className="text-xs text-red-300">{c.error || c.errorCode}</div>
                  ) : (
                    <div className="text-[12.5px] leading-relaxed text-zinc-300">
                      <MarkdownView content={c.content || '_No response body._'} />
                    </div>
                  )}
                  {typeof c.latencyMs === 'number' && (
                    <div className="mt-2 font-mono text-[10px] text-zinc-400">{c.latencyMs}ms</div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            (() => {
              const c = contributions.find((x) => x.provider === activeTab);
              if (!c) return null;
              return (
                <div className="rounded-md border border-nx-line2 bg-nx-panel p-3.5">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-100">
                      <span className={`h-2 w-2 rounded-full ${PROVIDER_DOT[c.provider]}`} />
                      {providerDisplay(c.provider)}
                    </span>
                    <span className="font-mono text-[10.5px] text-zinc-400">
                      {modelLabel(catalog, c.model)} · {c.effort}
                      {typeof c.latencyMs === 'number' ? ` · ${c.latencyMs}ms` : ''}
                    </span>
                  </div>
                  {isStragglerCut(c) ? (
                    <div className="text-xs italic text-zinc-400">Cut to save time.</div>
                  ) : (
                    <MarkdownView content={c.error || c.errorCode ? `**Error:** ${c.error || c.errorCode}` : c.content || '_No response body._'} />
                  )}
                </div>
              );
            })()
          )}
        </div>
      )}
    </div>
  );
}

export function ThreadCanvas({ messages, catalog, activeProjectName, onUseStarter, onOpenDiffInDrawer, onRetrySimulated, onMoveToNewThread }: Props) {
  const bottomRef = useRef<HTMLDivElement>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const hasStreaming = messages.some((m) => m.streaming);

  useEffect(() => {
    if (!hasStreaming) return;
    setNowMs(Date.now());
    const id = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [hasStreaming]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [messages.length, messages[messages.length - 1]?.content]);

  if (messages.length === 0) {
    return (
      <div className="flex flex-1 flex-col items-center justify-center px-6 pb-10">
        <div className="w-full max-w-[680px] text-center">
          <div className="nx-glass mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-2xl">
            <span className="nx-mark scale-125" aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
          </div>
          <h1 className="text-[22px] font-semibold tracking-tight text-zinc-100">
            What should we build next?
          </h1>
          <p className="mt-2 text-[13.5px] text-zinc-400">
            Claude, Antigravity, and Codex collaborating in <span className="font-medium text-zinc-200">{activeProjectName}</span>.
          </p>
          <div className="mt-7 grid grid-cols-1 gap-2 text-left sm:grid-cols-3">
            {STARTERS.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => onUseStarter(s)}
                className="rounded-xl border border-nx-line2 bg-nx-panel p-3.5 text-[12.5px] leading-relaxed text-zinc-300 transition-colors hover:border-nx-line3 hover:bg-nx-hi hover:text-zinc-100"
              >
                {s}
              </button>
            ))}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto px-4 py-6">
      <div className="mx-auto w-full max-w-[860px] space-y-7">
        {messages.map((msg, msgIdx) => {
          if (msg.role === 'user') {
            const modeLabel = EXECUTION_MODES.find((m) => m.id === msg.mode)?.short;
            return (
              <div key={msg.id} className="nx-rise flex flex-col items-end">
                <div className="nx-user-bubble max-w-[82%] rounded-[20px] px-4 py-2.5 text-[14px] leading-relaxed text-zinc-100 whitespace-pre-wrap break-words">
                  {msg.content}
                </div>
                <div className="mt-1 flex items-center gap-2 px-1 font-mono text-[10px] text-zinc-400">
                  {modeLabel && <span>{modeLabel}</span>}
                  {msg.projectId && <span>@{msg.projectId}</span>}
                </div>
              </div>
            );
          }

          let precedingUserPrompt = '';
          for (let k = msgIdx - 1; k >= 0; k--) {
            if (messages[k].role === 'user') {
              precedingUserPrompt = messages[k].content;
              break;
            }
          }

          const thinking = (msg.contributions ?? []).filter((c) => c.status === 'thinking');
          const errored = (msg.contributions ?? []).filter((c) => c.status === 'error');
          const cutMembers = (msg.contributions ?? []).filter((c) => isStragglerCut(c));
          const elapsedSec = msg.streaming && msg.startedAtMs ? Math.max(0, Math.floor((nowMs - msg.startedAtMs) / 1000)) : null;
          const effortEntries = Object.entries(msg.routing?.effort_adjustments ?? {});
          // One provider answered -> its colour; a combined answer keeps the triad rail.
          const railProvider = msg.synthesisBasis?.length === 1 ? msg.synthesisBasis[0] : (msg.contributions?.length === 1 ? msg.contributions[0].provider : undefined);
          return (
            <div key={msg.id} className="nx-assistant nx-rise min-w-0" data-rail={railProvider}>
              {/* Quiet Live Progress, Cut, & Error Pills */}
              {(thinking.length > 0 || cutMembers.length > 0 || (msg.streaming && errored.length > 0) || Boolean(msg.hedge)) && (
                <div className="mb-3 space-y-1.5">
                  <div className="flex flex-wrap items-center gap-2">
                    {thinking.map((c) => (
                      <span
                        key={c.provider}
                        className="inline-flex items-center gap-1.5 rounded-full border border-nx-line2 bg-nx-raised px-2.5 py-1 text-[11.5px] text-zinc-300"
                      >
                        <Loader2 className="h-3 w-3 animate-spin text-zinc-400" />
                        <span className={`h-1.5 w-1.5 rounded-full ${PROVIDER_DOT[c.provider]}`} />
                        <span>{providerDisplay(c.provider)}</span>
                        <span className="font-mono text-[10.5px] text-zinc-400">
                          {modelLabel(catalog, c.model)} · {c.effort}
                        </span>
                      </span>
                    ))}
                    {msg.hedge && (
                      <span className="inline-flex items-center gap-1.5 rounded-full border border-nx-line2 bg-nx-panel px-2.5 py-1 font-mono text-[10.5px] text-zinc-400">
                        backup started after {formatHedgeSeconds(msg.hedge.afterMs)}
                      </span>
                    )}
                    {cutMembers.map((c) => (
                      <span
                        key={c.provider}
                        className="inline-flex items-center gap-1.5 rounded-full border border-nx-line2 bg-nx-panel px-2.5 py-1 text-[11.5px] text-zinc-400"
                      >
                        <span>{providerDisplay(c.provider)}</span>
                        <span className="font-mono text-[10px] text-zinc-400">cut to save time</span>
                      </span>
                    ))}
                    {msg.streaming && errored.map((c) => (
                      <span
                        key={c.provider}
                        className="inline-flex items-center gap-1.5 rounded-full border border-red-500/30 bg-red-500/10 px-2.5 py-1 text-[11.5px] text-red-200"
                      >
                        <span>{providerDisplay(c.provider)}</span>
                        <span className="font-mono text-[10px] text-red-300/90">{c.errorCode || c.error || 'failed'}</span>
                      </span>
                    ))}
                  </div>
                  {thinking.some((c) => c.content.trim()) && (
                    <div className="space-y-1 pl-1">
                      {thinking.filter((c) => c.content.trim()).map((c) => (
                        <div key={`${c.provider}-preview`} className="truncate font-mono text-[11px] text-zinc-400">
                          <span className="text-zinc-300">{providerDisplay(c.provider)}:</span> {c.content.trim().slice(-140)}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* Unobtrusive Adaptive Routing, Unified Providers, Fresh Topic & Consensus Badges */}
              {(msg.topic?.fresh_context || msg.routing || (!msg.streaming && (msg.consensus || msg.hedged || (msg.synthesisBasis && msg.synthesisBasis.length >= 2)))) && (
                <div className="mb-2 flex flex-wrap items-center gap-1.5 font-mono text-[10.5px] text-zinc-400">
                  {!msg.streaming && msg.synthesisBasis && msg.synthesisBasis.length >= 2 && (
                    <span className="inline-flex items-center gap-1.5 rounded-full border border-nx-line2 bg-nx-panel px-2 py-0.5 text-zinc-200">
                      <span className="text-zinc-400">unified from</span>
                      {msg.synthesisBasis.map((pid) => (
                        <span key={pid} className="inline-flex items-center gap-1">
                          {isProviderId(pid) && <span className={`h-1.5 w-1.5 rounded-full ${PROVIDER_DOT[pid]}`} />}
                          <span>{displayProviderName(pid)}</span>
                        </span>
                      ))}
                    </span>
                  )}
                  {msg.topic?.fresh_context && (
                    <>
                      <span
                        title={msg.topic.reason || undefined}
                        className="inline-flex items-center gap-1 rounded-full border border-nx-line2 bg-nx-panel px-2 py-0.5 text-zinc-300"
                      >
                        New topic - fresh context
                      </span>
                      {!msg.streaming && onMoveToNewThread && precedingUserPrompt && (
                        <button
                          type="button"
                          onClick={() => onMoveToNewThread(precedingUserPrompt, msg)}
                          className="rounded-full border border-nx-line2 bg-nx-hi px-2 py-0.5 text-zinc-200 transition-colors hover:border-nx-line3 hover:bg-nx-hover"
                        >
                          Move to new thread
                        </button>
                      )}
                    </>
                  )}
                  {msg.routing && (
                    <span
                      title={msg.routing.reason}
                      className="inline-flex items-center gap-1 rounded-full border border-nx-line2 bg-nx-panel px-2 py-0.5 text-zinc-300"
                    >
                      <span>{msg.routing.requested}</span>
                      <span className="text-zinc-400">→</span>
                      <span>{msg.routing.resolved}</span>
                    </span>
                  )}
                  {msg.routing?.reason && (
                    <span className="max-w-full truncate text-zinc-400" title={msg.routing.reason}>
                      {msg.routing.reason}
                    </span>
                  )}
                  {effortEntries.length > 0 && (
                    <span className="rounded-full border border-nx-line2 bg-nx-panel px-2 py-0.5 text-zinc-400">
                      effort: {effortEntries.map(([p, ef]) => `${displayProviderName(p)}=${ef}`).join(', ')}
                    </span>
                  )}
                  {!msg.streaming && msg.hedged && (
                    <span className="rounded-full border border-nx-line2 bg-nx-panel px-2 py-0.5 text-zinc-300">
                      hedged
                    </span>
                  )}
                  {!msg.streaming && msg.consensus && (
                    <span className="rounded-full border border-nx-line2 bg-nx-panel px-2 py-0.5 text-zinc-300">
                      consensus: {msg.consensus.level} ({msg.consensus.score.toFixed(2)})
                    </span>
                  )}
                  {!msg.streaming && msg.consensus?.outliers && msg.consensus.outliers.length > 0 && (
                    <span className="rounded-full border border-amber-500/25 bg-amber-500/10 px-2 py-0.5 text-amber-300/90">
                      outlier: {msg.consensus.outliers.map(displayProviderName).join(', ')}
                    </span>
                  )}
                  {!msg.streaming && msg.skippedSynthesis === 'high_consensus' && (
                    <span className="rounded-full border border-emerald-500/25 bg-emerald-500/10 px-2 py-0.5 text-emerald-300/90">
                      fast-path
                    </span>
                  )}
                  {!msg.streaming && msg.degradedSynthesis && (
                    <span className="rounded-full border border-amber-500/25 bg-amber-500/10 px-2 py-0.5 text-amber-300/90">
                      central fallback
                    </span>
                  )}
                </div>
              )}

              {/* Failover hops pill */}
              {msg.failover && msg.failover.length > 0 && (
                <div className="mb-2 flex flex-wrap gap-1.5">
                  {msg.failover.map((h, idx) => (
                    <span key={idx} className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 font-mono text-[10.5px] text-amber-300">
                      failover: {h.from} → {h.to} ({h.reason})
                    </span>
                  ))}
                </div>
              )}

              {/* Simulated badge (CONTRACT.md rule: always mark simulated runs honestly) */}
              {msg.simulated && (
                <div className="mb-2 inline-flex rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 font-mono text-[10px] text-sky-300">
                  SIMULATED PREVIEW
                </div>
              )}

              {/* Unified Combined Response (or Provisional Draft while synthesis refines) */}
              {msg.content ? (
                <div>
                  {msg.provisional && (
                    <div className="mb-2 inline-flex items-center gap-1.5 rounded-full border border-nx-line2 bg-nx-panel px-2.5 py-0.5 font-mono text-[10.5px] text-zinc-400">
                      <Loader2 className="h-3 w-3 animate-spin text-zinc-400" />
                      <span>Draft, refining...</span>
                      {msg.provisionalProvider && (
                        <span className="text-zinc-400">· {displayProviderName(msg.provisionalProvider)}</span>
                      )}
                    </div>
                  )}
                  <MarkdownView content={msg.content} />
                </div>
              ) : msg.streaming ? (
                <div className="flex items-center gap-2 text-xs text-zinc-400">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>
                    {msg.synthesisStarted || thinking.length === 0
                      ? 'Synthesizing response…'
                      : `Running ${thinking.map((c) => providerDisplay(c.provider)).join(', ')}…`}
                  </span>
                  {elapsedSec !== null && <span className="font-mono text-[11px] text-zinc-400">{elapsedSec}s</span>}
                </div>
              ) : null}

              {/* Action when backend returned 409 dispatch_unavailable */}
              {msg.dispatchBlockedReason && onRetrySimulated && (
                <div className="mt-2.5">
                  <button
                    type="button"
                    onClick={() => {
                      const prevUser = [...messages].reverse().find((m) => m.role === 'user');
                      if (prevUser) onRetrySimulated(prevUser.content);
                    }}
                    className="rounded-lg border border-nx-line3 bg-nx-hi px-3 py-1.5 text-xs font-medium text-zinc-100 transition-colors hover:bg-nx-hover"
                  >
                    Run Simulated Preview
                  </button>
                </div>
              )}

              {/* Inline Diff Cards */}
              {msg.diffs && msg.diffs.length > 0 && (
                <div className="mt-3 space-y-1.5">
                  {msg.diffs.map((d) => (
                    <DiffCard key={d.path} card={d} onOpenDrawer={() => onOpenDiffInDrawer(d)} />
                  ))}
                </div>
              )}

              {/* Collapsible Compare Accordion */}
              {!msg.streaming && msg.contributions && (msg.mode === 'auto' || msg.mode === 'council' || msg.mode === 'parallel_split') && (
                <CompareAccordion contributions={msg.contributions} catalog={catalog} />
              )}

              {/* Subtle honest source tag */}
              {msg.source === 'plan_fallback' && (
                <div className="mt-2 font-mono text-[10.5px] text-zinc-400">
                  Persisted via /api/v1/plans/submit (waiting for /api/threads council backend)
                </div>
              )}
            </div>
          );
        })}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
