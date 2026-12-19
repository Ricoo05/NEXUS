import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, Check, ChevronDown, FolderGit2, Layers, SlidersHorizontal, Square } from 'lucide-react';
import {
  CUSTOM_MODEL_RE,
  EFFORT_LEVELS,
  EXECUTION_MODES,
  PRESETS,
  modelLabel,
  modelsForProvider,
  providerDisplay,
  type IntelligencePreset,
} from '../models';
import { PROVIDER_DOT, PROVIDER_IDS } from '../providers';
import type { ProjectManifest, ProviderId, ProviderStatus } from '../types';
import type { ComposerConfig, ExecutionModeV2, ModelOption, ProviderExecutionMode, ProviderSelection, ReasoningEffort } from '../v2Types';
import { ALL_PROJECTS } from './Sidebar';

interface Props {
  value: string;
  onChange: (text: string) => void;
  onSend: () => void;
  onStop?: () => void;
  sending: boolean;
  config: ComposerConfig;
  onConfigChange: (next: ComposerConfig) => void;
  catalog: ModelOption[];
  catalogSource: 'live_api' | 'default_catalog';
  executionModes?: Record<ProviderId, ProviderExecutionMode>;
  presetsOverride?: Partial<Record<IntelligencePreset, Record<ProviderId, ProviderSelection>>>;
  providersStatus?: ProviderStatus[];
  projects: ProjectManifest[];
  activeProjectId: string;
  onSelectProject: (id: string) => void;
  topicShiftHint?: { reason?: string; score?: number } | null;
  onStartFreshThread?: () => void;
  onKeepHere?: () => void;
}

export function Composer({
  value,
  onChange,
  onSend,
  onStop,
  sending,
  config,
  onConfigChange,
  catalog,
  catalogSource,
  executionModes,
  presetsOverride,
  providersStatus,
  projects,
  activeProjectId,
  onSelectProject,
  topicShiftHint,
  onStartFreshThread,
  onKeepHere,
}: Props) {
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [openMenu, setOpenMenu] = useState<'mode' | 'models' | 'project' | null>(null);
  const [projFilter, setProjFilter] = useState('');
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }, [value]);

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setOpenMenu(null);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpenMenu(null);
    };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, []);

  const currentMode = EXECUTION_MODES.find((m) => m.id === config.mode) ?? EXECUTION_MODES[0];
  const activeProjectLabel =
    activeProjectId === ALL_PROJECTS
      ? 'all-projects'
      : projects.find((p) => p.project_id === activeProjectId)?.name ?? activeProjectId;

  const filteredProjects = useMemo(() => {
    const q = projFilter.trim().toLowerCase();
    if (!q) return projects.slice(0, 12);
    return projects
      .filter((p) => [p.name, p.project_id].join(' ').toLowerCase().includes(q))
      .slice(0, 12);
  }, [projects, projFilter]);

  const applyPreset = (preset: IntelligencePreset) => {
    const def = presetsOverride?.[preset] ?? PRESETS[preset].models;
    onConfigChange({
      ...config,
      preset,
      providers: {
        claude: { ...config.providers.claude, ...def.claude },
        antigravity: { ...config.providers.antigravity, ...def.antigravity },
        codex: { ...config.providers.codex, ...def.codex },
      },
    });
  };

  const setProviderField = (pid: ProviderId, patch: Partial<{ enabled: boolean; model: string; effort: ReasoningEffort }>) => {
    onConfigChange({
      ...config,
      preset: 'custom',
      providers: {
        ...config.providers,
        [pid]: { ...config.providers[pid], ...patch },
      },
    });
  };

  const summaryPill =
    config.mode === 'single'
      ? `${providerDisplay(config.primary)} · ${modelLabel(catalog, config.providers[config.primary].model)}`
      : config.preset === 'custom'
      ? 'Custom Models'
      : PRESETS[config.preset].label;

  return (
    <div className="shrink-0 px-4 pb-4 pt-2" ref={menuRef}>
      {topicShiftHint && (
        <div
          role="status"
          className="nx-rise mx-auto mb-2 flex w-full max-w-[860px] flex-wrap items-center justify-between gap-2 rounded-xl border border-nx-line2 bg-nx-panel px-3.5 py-2 text-[12px] text-zinc-200"
        >
          <span className="min-w-0 truncate">
            New topic - start a fresh thread?
            {topicShiftHint.reason && <span className="ml-2 font-mono text-[10.5px] text-zinc-400">({topicShiftHint.reason})</span>}
          </span>
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={onStartFreshThread}
              className="rounded-lg border border-nx-line3 bg-nx-hi px-2.5 py-1 text-[11.5px] font-medium text-zinc-100 transition-colors hover:bg-nx-hover"
            >
              New thread
            </button>
            <button
              type="button"
              onClick={onKeepHere}
              className="rounded-lg border border-nx-line2 bg-transparent px-2.5 py-1 text-[11.5px] text-zinc-300 transition-colors hover:border-nx-line3 hover:text-zinc-100"
            >
              Keep here
            </button>
          </div>
        </div>
      )}
      <div className="nx-composer mx-auto w-full max-w-[860px]">
        {/* Popovers */}
        {openMenu === 'mode' && (
          <div
            role="menu"
            className="absolute bottom-[calc(100%+8px)] left-2 z-30 w-72 rounded-xl border border-nx-line2 bg-nx-raised p-1.5 shadow-2xl"
          >
            {EXECUTION_MODES.map((m) => {
              const selected = m.id === config.mode;
              return (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => {
                    onConfigChange({ ...config, mode: m.id as ExecutionModeV2 });
                    setOpenMenu(null);
                  }}
                  className={`flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left transition-colors ${
                    selected ? 'bg-white/[0.08] text-zinc-100' : 'text-zinc-300 hover:bg-white/[0.04]'
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="text-[12.5px] font-medium">{m.label}</div>
                    <div className="mt-0.5 text-[11px] leading-snug text-zinc-400">{m.description}</div>
                  </div>
                  {selected && <Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />}
                </button>
              );
            })}
          </div>
        )}

        {openMenu === 'models' && (
          <div
            role="dialog"
            aria-label="Model and reasoning effort"
            className="absolute bottom-[calc(100%+8px)] left-2 z-30 w-[440px] max-w-[calc(100vw-2rem)] rounded-xl border border-nx-line2 bg-nx-raised p-3.5 shadow-2xl"
          >
            <div className="mb-2.5 flex items-center justify-between">
              <span className="text-[12px] font-medium text-zinc-200">Models &amp; Reasoning Effort</span>
              <span className="font-mono text-[10px] text-zinc-400">
                {catalogSource === 'live_api' ? 'live /api/models' : 'default catalog'}
              </span>
            </div>

            {/* Presets */}
            <div className="mb-3 grid grid-cols-3 gap-1.5">
              {(['fast', 'balanced', 'max_intelligence'] as IntelligencePreset[]).map((key) => {
                const active = config.preset === key;
                return (
                  <button
                    key={key}
                    type="button"
                    onClick={() => applyPreset(key)}
                    className={`rounded-lg border px-2 py-1.5 text-[11.5px] font-medium transition-colors ${
                      active
                        ? 'border-zinc-400/60 bg-white/10 text-zinc-100'
                        : 'border-nx-line2 bg-nx-panel text-zinc-400 hover:text-zinc-200'
                    }`}
                  >
                    {PRESETS[key].label}
                  </button>
                );
              })}
            </div>

            {/* Per-AI controls */}
            <div className="space-y-2">
              {PROVIDER_IDS.map((pid) => {
                const sel = config.providers[pid];
                const list = modelsForProvider(catalog, pid);
                const selectedModel = list.find((m) => m.id === sel.model);
                const isSingleTarget = config.mode === 'single' && config.primary === pid;
                const execMode = executionModes?.[pid] ?? 'local_cli';
                const pHealth = providersStatus?.find((p) => p.id === pid);
                const stateLabel = pHealth?.paused ? 'paused' : pHealth?.state ?? 'unknown';
                const stateBad = pHealth?.paused || ['quota_exhausted', 'rate_limited', 'auth_required', 'offline'].includes(stateLabel);
                const activeOn = config.mode === 'single' ? isSingleTarget : sel.enabled;
                return (
                  <div
                    key={pid}
                    className={`space-y-1.5 rounded-lg border px-2.5 py-2 ${activeOn ? 'border-nx-line2 bg-nx-panel' : 'border-nx-line bg-nx-sunk opacity-75'}`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <label className="flex w-32 shrink-0 cursor-pointer items-center gap-2 text-left text-[12px] font-medium text-zinc-200">
                        <input
                          type={config.mode === 'single' ? 'radio' : 'checkbox'}
                          name="nexus-primary-provider"
                          aria-label={config.mode === 'single' ? `Select ${providerDisplay(pid)}` : `Enable ${providerDisplay(pid)}`}
                          checked={activeOn}
                          onChange={() =>
                            config.mode === 'single'
                              ? onConfigChange({ ...config, primary: pid })
                              : setProviderField(pid, { enabled: !sel.enabled })
                          }
                          className="h-3.5 w-3.5 accent-emerald-500"
                        />
                        <span className={`h-2 w-2 rounded-full ${activeOn ? PROVIDER_DOT[pid] : 'bg-zinc-600'}`} />
                        <span className={activeOn ? '' : 'text-zinc-400'}>{providerDisplay(pid)}</span>
                      </label>

                      <select
                        aria-label={`${providerDisplay(pid)} model`}
                        value={list.some((m) => m.id === sel.model) ? sel.model : '__custom__'}
                        onChange={(e) => {
                          if (e.target.value !== '__custom__') {
                            const nextModel = list.find((m) => m.id === e.target.value);
                            const patch: Partial<{ model: string; effort: ReasoningEffort }> = { model: e.target.value };
                            if (nextModel && !nextModel.efforts.includes(sel.effort)) {
                              patch.effort = nextModel.defaultEffort ?? nextModel.efforts[0];
                            }
                            setProviderField(pid, patch);
                          }
                        }}
                        className="min-w-0 flex-1 rounded-md border border-nx-line2 bg-nx-sunk px-2 py-1 text-[11.5px] text-zinc-200 focus:border-zinc-500 focus:outline-none"
                      >
                        {list.map((m) => (
                          <option key={m.id} value={m.id}>
                            {m.label}{m.verified === false ? ' (unverified)' : ''}
                          </option>
                        ))}
                        {!list.some((m) => m.id === sel.model) && (
                          <option value="__custom__">{sel.model} (custom)</option>
                        )}
                      </select>

                      <select
                        aria-label={`${providerDisplay(pid)} effort`}
                        value={sel.effort}
                        onChange={(e) => setProviderField(pid, { effort: e.target.value as ReasoningEffort })}
                        className="w-[82px] shrink-0 rounded-md border border-nx-line2 bg-nx-sunk px-2 py-1 font-mono text-[11px] text-zinc-200 focus:border-zinc-500 focus:outline-none"
                      >
                        {(selectedModel?.efforts ?? EFFORT_LEVELS).map((ef) => (
                          <option key={ef} value={ef}>
                            {ef}
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="flex items-center justify-between gap-2 pl-4 font-mono text-[9.5px] text-zinc-400">
                      <span className="flex items-center gap-1.5">
                        <span>{execMode}</span>
                        {pHealth && (
                          <span className={`rounded px-1 py-0.5 ${stateBad ? 'bg-red-500/15 text-red-300' : stateLabel === 'available' ? 'bg-emerald-500/10 text-emerald-300' : 'bg-zinc-800 text-zinc-400'}`}>
                            {stateLabel}
                          </span>
                        )}
                        {selectedModel?.verified === false && (
                          <span className="rounded bg-amber-500/10 px-1 py-0.5 text-amber-300/90">unverified id</span>
                        )}
                      </span>
                      <input
                        aria-label={`${providerDisplay(pid)} custom model`}
                        placeholder="custom model id"
                        defaultValue=""
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            const val = e.currentTarget.value.trim();
                            if (CUSTOM_MODEL_RE.test(val)) {
                              setProviderField(pid, { model: val });
                              e.currentTarget.value = '';
                            }
                          }
                        }}
                        className="w-32 rounded border border-nx-line2 bg-nx-sunk px-1.5 py-0.5 text-[9.5px] text-zinc-300 placeholder:text-zinc-400 focus:border-zinc-500 focus:outline-none"
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {openMenu === 'project' && (
          <div
            role="menu"
            className="absolute bottom-[calc(100%+8px)] left-2 z-30 w-72 rounded-xl border border-nx-line2 bg-nx-raised p-2 shadow-2xl"
          >
            <input
              aria-label="Filter project scope"
              value={projFilter}
              onChange={(e) => setProjFilter(e.target.value)}
              placeholder="Switch project scope…"
              className="mb-1.5 w-full rounded-lg border border-nx-line2 bg-nx-sunk px-2.5 py-1.5 text-[12px] text-zinc-100 placeholder:text-zinc-400 focus:outline-none"
            />
            <div className="max-h-56 space-y-0.5 overflow-y-auto">
              <button
                type="button"
                onClick={() => {
                  onSelectProject(ALL_PROJECTS);
                  setOpenMenu(null);
                }}
                className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12px] text-zinc-300 hover:bg-white/[0.06]"
              >
                <Layers className="h-3.5 w-3.5 text-zinc-400" />
                <span>@all-projects</span>
              </button>
              {filteredProjects.map((p) => (
                <button
                  key={p.project_id}
                  type="button"
                  onClick={() => {
                    onSelectProject(p.project_id);
                    setOpenMenu(null);
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12px] text-zinc-300 hover:bg-white/[0.06]"
                >
                  <FolderGit2 className="h-3.5 w-3.5 text-zinc-400" />
                  <span className="truncate">@{p.name}</span>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* Textarea */}
        <textarea
          ref={textareaRef}
          rows={1}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              if (!sending && value.trim()) onSend();
            }
          }}
          placeholder={`Ask Claude, Antigravity, and Codex in @${activeProjectLabel}…`}
          className="block max-h-[220px] w-full resize-none bg-transparent px-4 pt-3.5 pb-2 text-[14px] leading-relaxed text-zinc-100 placeholder:text-zinc-400 focus:outline-none"
        />

        {/* Inline Pill Bar */}
        <div className="flex items-center justify-between gap-2 px-2.5 pb-2.5">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            <button
              type="button"
              aria-expanded={openMenu === 'mode'}
              onClick={() => setOpenMenu((m) => (m === 'mode' ? null : 'mode'))}
              className="inline-flex items-center gap-1 rounded-full border border-nx-line2 bg-nx-hi px-2.5 py-1 text-[11.5px] font-medium text-zinc-200 transition-colors hover:border-nx-line3 hover:bg-nx-hover"
            >
              <span>{currentMode.short}</span>
              <ChevronDown className="h-3 w-3 text-zinc-400" />
            </button>

            <button
              type="button"
              aria-expanded={openMenu === 'models'}
              onClick={() => setOpenMenu((m) => (m === 'models' ? null : 'models'))}
              className="inline-flex items-center gap-1.5 rounded-full border border-nx-line2 bg-nx-hi px-2.5 py-1 text-[11.5px] text-zinc-300 transition-colors hover:border-nx-line3 hover:bg-nx-hover"
            >
              <SlidersHorizontal className="h-3 w-3 text-zinc-400" />
              <span className="truncate">{summaryPill}</span>
            </button>

            <button
              type="button"
              aria-expanded={openMenu === 'project'}
              onClick={() => setOpenMenu((m) => (m === 'project' ? null : 'project'))}
              className="inline-flex items-center gap-1 rounded-full border border-nx-line2 bg-transparent px-2.5 py-1 font-mono text-[11px] text-zinc-400 transition-colors hover:border-nx-line3 hover:bg-white/[0.04] hover:text-zinc-200"
            >
              <span className="truncate">@{activeProjectLabel}</span>
            </button>
          </div>

          {sending ? (
            <button
              type="button"
              onClick={onStop}
              aria-label="Stop generation"
              className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-zinc-200 text-zinc-950 transition-colors hover:bg-white"
            >
              <Square className="h-3.5 w-3.5 fill-current" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onSend}
              disabled={!value.trim()}
              aria-label="Send prompt"
              className="nx-send flex h-8 w-8 shrink-0 items-center justify-center rounded-full"
            >
              <ArrowUp className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
