import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { MotionConfig } from 'motion/react';
import {
  Activity,
  ArrowRightLeft,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Cpu,
  GitBranch,
  LayoutDashboard,
  Network,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
} from 'lucide-react';
import { api } from './api';
import { PROVIDER_AUTH_COMMAND, PROVIDER_BORDER_TOP, PROVIDER_IDS, executionMode, isProviderId } from './providers';
import { useEventStream } from './hooks/useEventStream';
import { CommandPalette } from './components/CommandPalette';
import { ComposerDock, type ComposerHandle } from './components/ComposerDock';
import { FailoverPanel } from './components/FailoverPanel';
import { FailoverSequencer } from './components/FailoverSequencer';
import { HudBar, isTauri } from './components/HudBar';
import { LogDrawer } from './components/LogDrawer';
import { ALL_PROJECTS, ProjectExplorer } from './components/ProjectExplorer';
import { TaskGraphView } from './components/TaskGraphView';
import { WorkloadPanel } from './components/WorkloadPanel';
import { ViewportShell, type ViewportMode } from './components/matrix/ViewportShell';
import { loadViewportPreference, prefersReducedMotion, saveViewportPreference, webglAvailable } from './components/matrix/webgl';
import type {
  AnalyticsData,
  ApprovalRecord,
  AuditEntry,
  AuthCheckReport,
  FailoverOverview,
  GitStatus,
  IsolationReport,
  MemoryRecord,
  NexusEvent,
  NexusSettings,
  NexusStatus,
  ProjectIndex,
  ProjectRecord,
  ProviderId,
  ReviewRecord,
  SyncResult,
  TaskRecord,
} from './types';

type TabId =
  | 'mission'
  | 'providers'
  | 'failover'
  | 'graph'
  | 'activity'
  | 'git'
  | 'reviews'
  | 'analytics'
  | 'memory'
  | 'settings'
  | 'security';

const NAV_ITEMS: Array<{ id: TabId; label: string; icon: typeof LayoutDashboard }> = [
  { id: 'mission', label: 'Mission Control', icon: LayoutDashboard },
  { id: 'providers', label: 'Provider Ops', icon: Cpu },
  { id: 'failover', label: 'Failover & Roles', icon: ArrowRightLeft },
  { id: 'graph', label: 'Task Graph', icon: Network },
  { id: 'activity', label: 'Live Activity', icon: Activity },
  { id: 'git', label: 'Git Operations', icon: GitBranch },
  { id: 'reviews', label: 'Review Center', icon: ShieldAlert },
  { id: 'analytics', label: 'Analytics', icon: BarChart3 },
  { id: 'memory', label: 'Project Memory', icon: BookOpen },
  { id: 'settings', label: 'Settings & Approvals', icon: SlidersHorizontal },
  { id: 'security', label: 'Security & Audit', icon: ShieldCheck },
];

const MAX_EVENTS = 500;

export function App() {
  const [tab, setTab] = useState<TabId>('mission');
  const [status, setStatus] = useState<NexusStatus | null>(null);
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [activeProject, setActiveProject] = useState<string>(ALL_PROJECTS);
  const [projectIndex, setProjectIndex] = useState<ProjectIndex | null>(null);
  const [rescanning, setRescanning] = useState(false);
  const [backendOk, setBackendOk] = useState(true);
  const [authReports, setAuthReports] = useState<Record<string, AuthCheckReport>>({});
  const [checking, setChecking] = useState(false);
  const [effectiveOrder, setEffectiveOrder] = useState<ProviderId[]>([...PROVIDER_IDS]);
  const [settingOrder, setSettingOrder] = useState<ProviderId[]>([...PROVIDER_IDS]);
  const [logOpen, setLogOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [fitSignal, setFitSignal] = useState(0);
  const [dryRunSignal, setDryRunSignal] = useState(0);
  const [viewport, setViewport] = useState<ViewportMode>(
    () => loadViewportPreference() ?? (prefersReducedMotion() || !webglAvailable() ? '2d' : '3d')
  );
  const composer = useRef<ComposerHandle>(null);
  const [tasks, setTasks] = useState<TaskRecord[]>([]);
  const [selectedTask, setSelectedTask] = useState<TaskRecord | null>(null);
  const [events, setEvents] = useState<NexusEvent[]>([]);
  const [gitStatus, setGitStatus] = useState<GitStatus | null>(null);
  const [reviews, setReviews] = useState<ReviewRecord[]>([]);
  const [memory, setMemory] = useState<MemoryRecord[]>([]);
  const [approvals, setApprovals] = useState<ApprovalRecord[]>([]);
  const [settings, setSettings] = useState<NexusSettings | null>(null);
  const [routingModes, setRoutingModes] = useState<string[]>([]);
  const [analytics, setAnalytics] = useState<AnalyticsData | null>(null);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [isolation, setIsolation] = useState<IsolationReport | null>(null);
  const [failoverOverview, setFailoverOverview] = useState<FailoverOverview | null>(null);
  const [probing, setProbing] = useState(false);

  const [banner, setBanner] = useState<{ kind: 'error' | 'info'; text: string } | null>(null);
  const [promptText, setPromptText] = useState('');
  const [projForm, setProjForm] = useState({ id: '', name: '', repo_path: '', default_branch: 'main' });
  const [evProviderFilter, setEvProviderFilter] = useState<string>('all');
  const [evSeverityFilter, setEvSeverityFilter] = useState<string>('all');
  const [reviewFilter, setReviewFilter] = useState<string>('all');
  const [memQuery, setMemQuery] = useState('');
  const [memForm, setMemForm] = useState({ category: 'decision', title: '', content: '' });
  const [revForm, setRevForm] = useState({
    task_id: '',
    reviewing_provider: 'claude' as ProviderId,
    severity: 'medium',
    location: '',
    evidence: '',
    remediation: '',
  });

  const notify = (kind: 'error' | 'info', text: string) => setBanner({ kind, text });

  const refreshCore = useCallback(async () => {
    try {
      const [st, pj, tk, ev, rv, mm, ap, sg, an, au, iso, fo, idx, ar] = await Promise.all([
        api.getStatus(),
        api.getProjects(),
        api.getTasks(),
        api.getEvents(0),
        api.getReviews(),
        api.getMemory(),
        api.getApprovals(),
        api.getSettings(),
        api.getAnalytics(),
        api.getAudit(),
        api.getIsolationStatus(false),
        api.getFailoverOverview(),
        api.getProjectIndex().catch(() => null),
        api.getAuthReports().catch(() => null),
      ]);
      setBackendOk(true);
      setProjectIndex(idx);
      if (ar?.reports) setAuthReports(ar.reports);
      const asIds = (v: string[] | undefined) => (v ?? []).filter(isProviderId) as ProviderId[];
      if (asIds(sg.effective_provider_order).length) setEffectiveOrder(asIds(sg.effective_provider_order));
      if (asIds(sg.settings.provider_order).length) setSettingOrder(asIds(sg.settings.provider_order));
      setStatus(st);
      setProjects(pj.projects);
      setTasks(tk.tasks);
      setEvents(ev.events.slice(-MAX_EVENTS));
      setReviews(rv.reviews);
      setMemory(mm.items);
      setApprovals(ap.approvals);
      setSettings(sg.settings);
      setRoutingModes(sg.routing_modes);
      setAnalytics(an);
      setAudit(au.entries);
      setIsolation(iso);
      setFailoverOverview(fo);
    } catch (err) {
      setBackendOk(false);
      notify('error', `Backend unreachable: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, []);

  const refreshGit = useCallback(async (projectId?: string) => {
    try {
      const gs = await api.getGitStatus(projectId && projectId !== 'default' ? projectId : undefined);
      setGitStatus(gs);
    } catch (err) {
      notify('error', `Git status error: ${err instanceof Error ? err.message : String(err)}`);
    }
  }, []);

  useEffect(() => {
    void refreshCore();
    void refreshGit();
    const interval = window.setInterval(() => {
      void api
        .getStatus()
        .then((st) => {
          setStatus(st);
          setBackendOk(true);
        })
        .catch(() => setBackendOk(false));
    }, 5000);
    return () => window.clearInterval(interval);
  }, [refreshCore, refreshGit]);

  const streamMode = useEventStream(setEvents, MAX_EVENTS);

  const filteredEvents = useMemo(
    () =>
      events.filter((e) => {
        if (evProviderFilter !== 'all' && e.provider !== evProviderFilter) return false;
        if (evSeverityFilter !== 'all' && e.severity !== evSeverityFilter) return false;
        return true;
      }),
    [events, evProviderFilter, evSeverityFilter]
  );

  const filteredReviews = useMemo(
    () => reviews.filter((r) => reviewFilter === 'all' || r.severity === reviewFilter),
    [reviews, reviewFilter]
  );

  const handleDispatch = async () => {
    if (!promptText.trim()) return;
    try {
      const res = await api.submitPlan(activeProject, promptText.trim());
      setPromptText('');
      notify(
        'info',
        `Planned ${res.tasks.length} DAG tasks for ${activeLabel} in the coordinator ledger (dispatch remains ${res.dispatch_ready ? 'ready' : `blocked: ${res.dispatch_reason}`}).`
      );
      await refreshCore();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleRescan = async () => {
    setRescanning(true);
    try {
      const report = await api.rescanProjects();
      notify('info', `Indexed ${report.total_projects} projects across ${report.roots.length} workspace roots in ${report.duration_ms} ms.`);
      setProjectIndex(await api.getProjectIndex());
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    } finally {
      setRescanning(false);
    }
  };

  const handleSync = async (id: string, dryRun: boolean): Promise<SyncResult> => {
    const result = await api.syncProjectContext(id, dryRun);
    if (!dryRun) {
      notify('info', result.changed.length ? `Synced ${result.changed.join(', ')} for ${id}.` : `Shared context for ${id} was already up to date.`);
      setProjectIndex(await api.getProjectIndex());
    }
    return result;
  };

  const handleRunAuthCheck = async () => {
    setChecking(true);
    try {
      const res = await api.runAuthCheck();
      setAuthReports(res.reports);
      notify('info', 'Zero-token health check finished for claude, antigravity and codex.');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    } finally {
      setChecking(false);
    }
  };

  const saveOrder = async (next: ProviderId[]) => {
    const previous = settingOrder;
    setSettingOrder(next);
    setEffectiveOrder(next);
    try {
      await api.updateSettings({ provider_order: next });
      await refreshCore();
    } catch (err) {
      setSettingOrder(previous);
      notify('error', err instanceof Error ? err.message : String(err));
      await refreshCore();
    }
  };

  const handleSetRouting = async (mode: string) => {
    try {
      const res = await api.updateSettings({ routing_mode: mode });
      setSettings(res.settings);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const changeViewport = (v: ViewportMode) => {
    setViewport(v);
    saveViewportPreference(v);
  };

  const handleRegisterProject = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await api.createProject(projForm);
      setProjForm({ id: '', name: '', repo_path: '', default_branch: 'main' });
      notify('info', 'Project registered.');
      await refreshCore();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleControl = async (action: 'pause' | 'resume' | 'stop') => {
    try {
      if (action === 'pause') await api.pauseAll();
      if (action === 'resume') await api.resumeAll();
      if (action === 'stop') await api.emergencyStop();
      await refreshCore();
      notify('info', `Backend confirmed control action: ${action.toUpperCase()}`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleProviderToggle = async (id: ProviderId, paused: boolean) => {
    try {
      if (paused) await api.resumeProvider(id);
      else await api.pauseProvider(id);
      await refreshCore();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleRunProbe = async () => {
    setProbing(true);
    try {
      const report = await api.getIsolationStatus(true);
      setIsolation(report);
      notify(report.ok ? 'info' : 'error', report.ok ? 'AppContainer boundary self-test PASSED.' : 'AppContainer self-test reported failure.');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    } finally {
      setProbing(false);
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'j') {
        e.preventDefault();
        setLogOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  // Native shell (Tauri) -> UI events: tray "Rescan Projects" and the global Ctrl+Shift+N shortcut.
  const rescanRef = useRef(handleRescan);
  rescanRef.current = handleRescan;
  useEffect(() => {
    if (!isTauri()) return undefined;
    let cancelled = false;
    const unlisteners: Array<() => void> = [];
    void import('@tauri-apps/api/event')
      .then(async ({ listen }) => {
        const subs = await Promise.all([
          listen('nexus://rescan', () => void rescanRef.current()),
          listen('nexus://focus-composer', () => composer.current?.focus()),
        ]);
        if (cancelled) subs.forEach((off) => off());
        else unlisteners.push(...subs);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
      unlisteners.forEach((off) => off());
    };
  }, []);

  const providers = status?.providers ?? [];
  const execMode = executionMode(providers);
  const manifests = projectIndex?.projects ?? [];
  const indexedTotal = projectIndex?.total ?? status?.projects_indexed ?? 0;
  const activeManifest = manifests.find((m) => m.project_id === activeProject);
  const activeLabel = activeProject === ALL_PROJECTS ? '@all-projects' : `@${activeManifest?.name ?? activeProject}`;
  const composerProjects = useMemo(() => {
    const known = new Set(manifests.map((m) => m.project_id));
    return [
      { id: ALL_PROJECTS, label: '@all-projects' },
      ...manifests.map((m) => ({ id: m.project_id, label: `@${m.name}` })),
      ...projects.filter((p) => !known.has(p.id)).map((p) => ({ id: p.id, label: `@${p.id}` })),
    ];
  }, [manifests, projects]);
  const eligibleCount = providers.filter((p) => !p.paused && p.state !== 'quota_exhausted' && p.state !== 'auth_required' && p.state !== 'permission_blocked' && p.state !== 'offline' && (p.installed || p.state !== 'unknown')).length;

  const reassign = (taskId: string, provider: ProviderId) =>
    void api
      .reassignTask(taskId, provider, 'manual reassignment from Command Matrix')
      .then(() => refreshCore())
      .catch((err) => notify('error', err instanceof Error ? err.message : String(err)));
  const cancel = (taskId: string) =>
    void api
      .cancelTask(taskId)
      .then(() => refreshCore())
      .catch((err) => notify('error', err instanceof Error ? err.message : String(err)));

  const paletteActions = {
    dispatchNewTask: () => {
      setTab('mission');
      window.setTimeout(() => composer.current?.focus(), 0);
    },
    runHealthCheck: () => void handleRunAuthCheck(),
    simulateFailover: () => {
      setTab('failover');
      setDryRunSignal((n) => n + 1);
    },
    toggleConsole: () => setLogOpen((v) => !v),
    setRouting: (mode: string) => void handleSetRouting(mode),
    promoteNextProvider: () => {
      if (effectiveOrder.length > 1) void saveOrder([effectiveOrder[1], effectiveOrder[0], ...effectiveOrder.slice(2)]);
    },
    fitGraph: () => setFitSignal((n) => n + 1),
    rescanProjects: () => void handleRescan(),
    syncContext: () => {
      if (activeProject === ALL_PROJECTS) {
        notify('info', 'Select a project first, then sync its shared context.');
        return;
      }
      setTab('mission');
      void handleSync(activeProject, true)
        .then((r) => notify('info', `Preview for ${activeProject}: ${r.files.map((f) => `${f.file} ${f.action}`).join(', ')}. Press Sync in Shared Projects to apply.`))
        .catch((err) => notify('error', err instanceof Error ? err.message : String(err)));
    },
    toggleViewport: () => changeViewport(viewport === '3d' ? '2d' : '3d'),
    viewport,
    projects: manifests.map((m) => ({ id: m.project_id, label: m.name, origin: m.is_self ? 'nexus' : m.origin_source })),
    switchProject: (id: string) => {
      setActiveProject(id);
      setTab('mission');
    },
    goTo: NAV_ITEMS.map((n) => ({ id: n.id, label: n.label, run: () => setTab(n.id) })),
  };

  return (
    <MotionConfig reducedMotion="user">
    <div className="flex h-screen flex-col overflow-hidden bg-surface-0 text-zinc-100">
      <HudBar
        status={status}
        backendOk={backendOk}
        stream={streamMode}
        mode={execMode}
        projectLabel={activeLabel}
        projectCount={indexedTotal}
        viewport={viewport}
        onViewport={changeViewport}
        onPalette={() => setPaletteOpen(true)}
        onProjectPill={() => setPaletteOpen(true)}
        onRefresh={() => void refreshCore()}
        onControl={(a) => void handleControl(a)}
      />
      <div className="flex min-h-0 flex-1">
        <nav className="flex w-12 shrink-0 flex-col items-center border-r border-surface-border bg-surface-1/90 py-2" aria-label="NEXUS navigation">
          <div className="flex-1 space-y-1">
            {NAV_ITEMS.map((item) => {
              const Icon = item.icon;
              const active = tab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  aria-label={item.label}
                  title={item.label}
                  aria-current={active ? 'page' : undefined}
                  onClick={() => {
                    setTab(item.id);
                    if (item.id === 'git') void refreshGit(projects.some((p) => p.id === activeProject) ? activeProject : undefined);
                  }}
                  className={`flex h-9 w-9 items-center justify-center border transition-colors ${
                    active ? 'border-surface-border bg-surface-2 text-zinc-100' : 'border-transparent text-zinc-500 hover:bg-surface-2/60 hover:text-zinc-200'
                  }`}
                >
                  <Icon className="h-4 w-4" />
                </button>
              );
            })}
          </div>
          <div className="pb-1 text-center font-mono text-[8px] leading-tight text-zinc-600">
            PAID API
            <div className={`text-[10px] font-semibold ${status?.paid_api_fallback ? 'text-red-400' : 'text-codex'}`}>
              {status?.paid_api_fallback ? 'ON' : 'OFF'}
            </div>
          </div>
        </nav>

        <div className="flex min-w-0 flex-1 flex-col">
          {banner && (
            <div
              role="status"
              className={`flex items-center justify-between border-b px-4 py-1.5 font-mono text-xs ${
                banner.kind === 'error' ? 'border-red-500/30 bg-red-500/10 text-red-300' : 'border-codex/30 bg-codex/10 text-codex'
              }`}
            >
              <span>{banner.text}</span>
              <button type="button" onClick={() => setBanner(null)} className="text-[10px] underline">
                DISMISS
              </button>
            </div>
          )}

          <main className={`hud-grid min-h-0 flex-1 ${tab === 'mission' ? 'overflow-hidden' : 'overflow-y-auto p-5'}`}>
          {tab === 'mission' && (
            <div className="flex h-full min-h-0">
              <aside className="hidden w-72 shrink-0 flex-col overflow-hidden border-r border-surface-border bg-surface-1/85 lg:flex">
                <ProjectExplorer
                  projects={manifests}
                  total={indexedTotal}
                  roots={projectIndex?.roots ?? []}
                  active={activeProject}
                  onActive={setActiveProject}
                  onRescan={() => void handleRescan()}
                  rescanning={rescanning}
                  lastScannedAt={projectIndex?.last_scanned_at ?? null}
                  onSync={handleSync}
                />
                <div className="max-h-[46%] shrink-0 overflow-y-auto">
                  <WorkloadPanel tasks={tasks} providers={providers} authReports={authReports} onRunCheck={() => void handleRunAuthCheck()} checking={checking} />
                </div>
              </aside>
              <div className="flex min-w-0 flex-1 flex-col gap-2 p-2">
                <div className="grid shrink-0 grid-cols-5 gap-2">
                  {[
                    { label: 'TOTAL TASKS', val: status?.task_counts.total ?? 0 },
                    { label: 'VERIFIED DONE', val: status?.task_counts.done ?? 0 },
                    { label: 'RUNNING', val: status?.task_counts.running ?? 0 },
                    { label: 'QUEUED', val: status?.task_counts.queued ?? 0 },
                    { label: 'APPROVALS', val: status?.pending_approvals ?? 0 },
                  ].map((k) => (
                    <div key={k.label} className="hud-glass px-3 py-1.5">
                      <div className="font-mono text-[9px] tracking-wider text-zinc-500">{k.label}</div>
                      <div className="font-mono text-lg font-semibold tabular-nums leading-tight text-zinc-100">{k.val}</div>
                    </div>
                  ))}
                </div>
                <div className="min-h-0 flex-1">
                  <ViewportShell
                    mode={viewport}
                    onMode={changeViewport}
                    providers={providers}
                    tasks={tasks}
                    order={effectiveOrder}
                    failover={failoverOverview}
                    projectId={activeProject}
                    projectLabel={activeLabel}
                    hubLabel={`${execMode.toUpperCase()} · ${eligibleCount}/${providers.length || 3} ELIGIBLE`}
                    dispatchReady={!!status?.dispatch_ready}
                    dispatchReason={status?.dispatch_reason ?? 'loading'}
                    fitSignal={fitSignal}
                    onReassign={reassign}
                    onCancel={cancel}
                    selectedTask={selectedTask}
                    onSelectTask={setSelectedTask}
                  />
                </div>
              </div>
              <aside className="hidden w-64 shrink-0 flex-col overflow-hidden border-l border-surface-border bg-surface-1/85 xl:flex">
                <FailoverSequencer
                  order={effectiveOrder}
                  providers={providers}
                  authReports={authReports}
                  settings={settings}
                  onReorder={(next) => void saveOrder(next)}
                  overridden={settingOrder.join() !== effectiveOrder.join()}
                />
              </aside>
            </div>
          )}

          {tab === 'providers' && (
            <div className="space-y-4">
              <div className="flex items-center justify-between">
                <h2 className="font-mono text-xs font-semibold uppercase tracking-wider text-zinc-300">
                  Provider Operations
                </h2>
                <button
                  type="button"
                  onClick={() => void api.getProviders(true).then(() => refreshCore())}
                  className="rounded-sm border border-surface-border bg-surface-2 px-2.5 py-1 font-mono text-xs text-zinc-200 hover:bg-zinc-800"
                >
                  RUN CLI DISCOVERY
                </button>
              </div>
              <div className="grid gap-4 md:grid-cols-2">
                {(status?.providers ?? []).map((p) => {
                  const accent = isProviderId(p.id) ? PROVIDER_BORDER_TOP[p.id] : 'border-t-zinc-600';
                  return (
                    <div key={p.id} className={`border border-surface-border border-t-2 ${accent} bg-surface-1 p-4`}>
                      <div className="flex items-center justify-between">
                        <span className="font-mono text-sm font-bold uppercase">{p.id}</span>
                        <button
                          type="button"
                          onClick={() => void handleProviderToggle(p.id, p.paused)}
                          className="rounded-sm border border-surface-border bg-surface-2 px-2.5 py-1 font-mono text-[11px] hover:bg-zinc-800"
                        >
                          {p.paused ? 'RESUME' : 'PAUSE'}
                        </button>
                      </div>
                      <dl className="mt-3 grid grid-cols-2 gap-y-2 font-mono text-xs">
                        <dt className="text-zinc-500">State</dt>
                        <dd>{p.paused ? 'paused' : p.state}</dd>
                        <dt className="text-zinc-500">Installed</dt>
                        <dd>{p.installed ? 'yes' : 'no'}</dd>
                        <dt className="text-zinc-500">Version</dt>
                        <dd>{p.version}</dd>
                        <dt className="text-zinc-500">Auth</dt>
                        <dd>{p.authentication}</dd>
                        <dt className="text-zinc-500">Quota</dt>
                        <dd className="text-amber-300">{p.quota.toUpperCase()}</dd>
                        <dt className="text-zinc-500">Billing</dt>
                        <dd className="text-amber-300">{p.billing.toUpperCase()}</dd>
                        <dt className="text-zinc-500">Cooldown</dt>
                        <dd>{p.cooldown_until ?? 'none'}</dd>
                        <dt className="text-zinc-500">Last Error</dt>
                        <dd className="truncate text-red-300">{p.last_error ?? 'none'}</dd>
                      </dl>
                      <div className="mt-3 border-t border-surface-border pt-2 font-mono text-[10px] text-zinc-500">
                        Isolated auth command:{' '}
                        <code>{isProviderId(p.id) ? PROVIDER_AUTH_COMMAND[p.id] : 'n/a'}</code>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {tab === 'failover' && (
            <FailoverPanel
              overview={failoverOverview}
              tasks={tasks}
              onRefresh={refreshCore}
              onNotify={notify}
              settingOrder={settingOrder}
              effectiveOrder={effectiveOrder}
              authReports={authReports}
              onRunAuthCheck={handleRunAuthCheck}
              dryRunSignal={dryRunSignal}
            />
          )}

          {tab === 'graph' && (
            <div className="h-[calc(100vh-9rem)] min-h-[420px]">
              <TaskGraphView
                tasks={tasks}
                providers={providers}
                handoffs={failoverOverview?.handoffs ?? []}
                checkpoints={(failoverOverview?.checkpoints ?? []) as Array<Record<string, unknown>>}
                dispatchReady={!!status?.dispatch_ready}
                dispatchReason={status?.dispatch_reason ?? 'loading'}
                selectedId={selectedTask?.id ?? null}
                onSelect={setSelectedTask}
                onReassign={reassign}
                onCancel={cancel}
                fitSignal={fitSignal}
                className="h-full"
              />
            </div>
          )}

          {tab === 'activity' && (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2 font-mono text-xs">
                <select value={evProviderFilter} onChange={(e) => setEvProviderFilter(e.target.value)} className="rounded-sm border border-surface-border bg-surface-1 px-2 py-1">
                  <option value="all">All providers</option>
                  {PROVIDER_IDS.map((pid) => (
                    <option key={pid} value={pid}>{pid}</option>
                  ))}
                </select>
                <select value={evSeverityFilter} onChange={(e) => setEvSeverityFilter(e.target.value)} className="rounded-sm border border-surface-border bg-surface-1 px-2 py-1">
                  <option value="all">All severities</option>
                  <option value="info">info</option>
                  <option value="warning">warning</option>
                  <option value="error">error</option>
                  <option value="critical">critical</option>
                </select>
                <span className="text-zinc-500">{filteredEvents.length} events (bounded max {MAX_EVENTS})</span>
              </div>
              <div className="max-h-[520px] overflow-y-auto border border-surface-border bg-surface-1 font-mono text-xs">
                {filteredEvents.length === 0 ? (
                  <div className="p-4 text-zinc-500">No events recorded yet.</div>
                ) : (
                  filteredEvents.slice().reverse().map((ev) => (
                    <div key={ev.id} className="flex items-start gap-3 border-b border-surface-border/60 px-3 py-2">
                      <span className="w-40 shrink-0 text-[10px] text-zinc-500">{ev.ts}</span>
                      <span className={`w-16 shrink-0 uppercase ${ev.severity === 'critical' || ev.severity === 'error' ? 'text-red-400' : ev.severity === 'warning' ? 'text-amber-400' : 'text-zinc-400'}`}>
                        {ev.severity}
                      </span>
                      <span className="w-24 shrink-0 text-zinc-400">{ev.provider ?? 'system'}</span>
                      <span className="min-w-0 flex-1 break-words text-zinc-200">{ev.message}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}

          {tab === 'git' && (
            <div className="space-y-4 font-mono text-xs">
              {!gitStatus?.available ? (
                <div className="border border-surface-border bg-surface-1 p-4 text-zinc-400">
                  Git inspection unavailable: {gitStatus?.reason ?? 'loading'}
                </div>
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-4 border border-surface-border bg-surface-1 p-3">
                    <span>REPO: {gitStatus.repo_path}</span>
                    <span>BRANCH: <strong className="text-codex">{gitStatus.branch}</strong></span>
                    <span>HEAD: {gitStatus.head_sha}</span>
                    <span className="rounded-sm border border-surface-border px-1.5 py-0.5 text-[10px] text-zinc-400">READ-ONLY</span>
                  </div>
                  <div className="grid gap-4 md:grid-cols-2">
                    <div className="border border-surface-border bg-surface-1 p-3">
                      <div className="mb-2 font-semibold text-zinc-300">Branches ({gitStatus.branches?.length ?? 0})</div>
                      {(gitStatus.branches ?? []).map((b) => (
                        <div key={b.name} className="flex items-center justify-between gap-3 border-b border-surface-border/50 py-1">
                          <span className="min-w-0 truncate">{b.name} {b.protected && <span className="text-amber-400">[protected]</span>}</span>
                          <span className="shrink-0 text-zinc-500">{b.sha}</span>
                        </div>
                      ))}
                    </div>
                    <div className="border border-surface-border bg-surface-1 p-3">
                      <div className="mb-2 font-semibold text-zinc-300">Recent Commits</div>
                      {(gitStatus.commits ?? []).map((c) => (
                        <div key={c.sha} className="border-b border-surface-border/50 py-1">
                          <span className="text-antigravity">{c.sha}</span> <span className="text-zinc-200">{c.subject}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                  <div className="border border-surface-border bg-surface-1 p-3">
                    <div className="mb-2 font-semibold text-zinc-300">Active Worktrees ({gitStatus.worktrees?.length ?? 0})</div>
                    {(gitStatus.worktrees ?? []).map((w, i) => (
                      <div key={i} className="border-b border-surface-border/50 py-1 text-zinc-300">
                        {w.worktree} — {w.branch ?? w.HEAD}
                      </div>
                    ))}
                  </div>
                  <pre className="max-h-72 overflow-auto border border-surface-border bg-surface-0 p-3 text-[11px] text-zinc-300">
                    {gitStatus.diff || '(clean working tree — no unstaged diff)'}
                  </pre>
                </>
              )}
            </div>
          )}

          {tab === 'reviews' && (
            <div className="grid gap-4 lg:grid-cols-3 font-mono text-xs">
              <div className="space-y-3 lg:col-span-2">
                <select value={reviewFilter} onChange={(e) => setReviewFilter(e.target.value)} className="rounded-sm border border-surface-border bg-surface-1 px-2 py-1">
                  <option value="all">All severities</option>
                  <option value="critical">critical</option>
                  <option value="high">high</option>
                  <option value="medium">medium</option>
                  <option value="low">low</option>
                </select>
                <div className="border border-surface-border bg-surface-1">
                  {filteredReviews.length === 0 ? (
                    <div className="p-4 text-zinc-500">No review findings recorded yet.</div>
                  ) : (
                    filteredReviews.map((r) => (
                      <div key={r.id} className="border-b border-surface-border/60 p-3">
                        <div className="flex items-center justify-between">
                          <span><strong className="uppercase text-amber-400">{r.severity}</strong> · {r.task_id} · {r.location}</span>
                          <span className="text-zinc-500">{r.status}</span>
                        </div>
                        <p className="mt-1 text-zinc-300">{r.evidence}</p>
                        <p className="mt-1 text-zinc-500">Remediation: {r.remediation}</p>
                        <div className="mt-2 flex gap-2">
                          {(['accepted', 'remediated', 'dismissed'] as const).map((dec) => (
                            <button key={dec} type="button" onClick={() => void api.decideReview(r.id, dec).then(refreshCore)} className="rounded-sm border border-surface-border bg-surface-2 px-2 py-0.5 text-[10px] hover:bg-zinc-800">
                              {dec.toUpperCase()}
                            </button>
                          ))}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void api.createReview(revForm).then(() => {
                    setRevForm({ task_id: '', reviewing_provider: 'claude', severity: 'medium', location: '', evidence: '', remediation: '' });
                    return refreshCore();
                  }).catch((err) => notify('error', err instanceof Error ? err.message : String(err)));
                }}
                className="space-y-2 border border-surface-border bg-surface-1 p-4"
              >
                <div className="font-semibold uppercase text-zinc-300">Log Finding</div>
                <input required placeholder="task_id" value={revForm.task_id} onChange={(e) => setRevForm((f) => ({ ...f, task_id: e.target.value }))} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1" />
                <select value={revForm.severity} onChange={(e) => setRevForm((f) => ({ ...f, severity: e.target.value }))} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1">
                  <option value="critical">critical</option><option value="high">high</option><option value="medium">medium</option><option value="low">low</option>
                </select>
                <input required placeholder="file:line" value={revForm.location} onChange={(e) => setRevForm((f) => ({ ...f, location: e.target.value }))} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1" />
                <textarea required placeholder="Evidence" value={revForm.evidence} onChange={(e) => setRevForm((f) => ({ ...f, evidence: e.target.value }))} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1" rows={2} />
                <textarea required placeholder="Remediation" value={revForm.remediation} onChange={(e) => setRevForm((f) => ({ ...f, remediation: e.target.value }))} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1" rows={2} />
                <button type="submit" className="w-full rounded-sm border border-surface-border bg-surface-2 py-1.5 hover:bg-zinc-800">ADD FINDING</button>
              </form>
            </div>
          )}

          {tab === 'analytics' && analytics && (
            <div className="space-y-4 font-mono text-xs">
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <div className="border border-surface-border bg-surface-1 p-3"><div className="text-[10px] text-zinc-500">TOTAL TASKS</div><div className="mt-1 text-2xl">{analytics.total_tasks}</div></div>
                <div className="border border-surface-border bg-surface-1 p-3"><div className="text-[10px] text-zinc-500">DURATION (MS)</div><div className="mt-1 text-2xl">{analytics.total_duration_ms}</div></div>
                <div className="border border-surface-border bg-surface-1 p-3"><div className="text-[10px] text-zinc-500">RETRIES</div><div className="mt-1 text-2xl">{analytics.total_retries}</div></div>
                <div className="border border-surface-border bg-surface-1 p-3"><div className="text-[10px] text-zinc-500">FAILOVERS</div><div className="mt-1 text-2xl">{analytics.total_failovers}</div></div>
              </div>
              <div className="grid gap-4 md:grid-cols-2">
                {analytics.providers.map((p) => (
                  <div key={p.id} className="border border-surface-border bg-surface-1 p-4">
                    <div className="font-semibold uppercase">{p.id}</div>
                    <div className="mt-2 space-y-1 text-zinc-300">
                      <div>Assigned tasks: {analytics.by_provider[p.id] ?? 0}</div>
                      <div>Observed runs: {p.observed_runs} · Failures: {p.observed_failures}</div>
                      <div>Remaining quota: <span className="text-amber-300">{p.quota.toUpperCase()}</span></div>
                      <div>Billing: <span className="text-amber-300">{p.billing.toUpperCase()}</span></div>
                    </div>
                  </div>
                ))}
              </div>
              <p className="text-zinc-500">{analytics.note}</p>
            </div>
          )}

          {tab === 'memory' && (
            <div className="grid gap-4 lg:grid-cols-3 font-mono text-xs">
              <div className="space-y-3 lg:col-span-2">
                <div className="flex gap-2">
                  <input value={memQuery} onChange={(e) => setMemQuery(e.target.value)} placeholder="Search decisions, contracts, checkpoints..." className="flex-1 rounded-sm border border-surface-border bg-surface-1 px-2.5 py-1.5" />
                  <button type="button" onClick={() => void api.getMemory(memQuery).then((r) => setMemory(r.items))} className="rounded-sm border border-surface-border bg-surface-2 px-3">SEARCH</button>
                </div>
                <div className="border border-surface-border bg-surface-1">
                  {memory.length === 0 ? <div className="p-4 text-zinc-500">No memory records yet.</div> : memory.map((m) => (
                    <div key={m.id} className="border-b border-surface-border/60 p-3">
                      <div className="flex justify-between"><strong className="text-zinc-100">{m.title}</strong><span className="text-zinc-500">{m.category}</span></div>
                      <p className="mt-1 whitespace-pre-wrap text-zinc-300">{m.content}</p>
                    </div>
                  ))}
                </div>
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  void api.createMemory({ project_id: activeProject, ...memForm }).then(() => {
                    setMemForm({ category: 'decision', title: '', content: '' });
                    return refreshCore();
                  });
                }}
                className="space-y-2 border border-surface-border bg-surface-1 p-4"
              >
                <div className="font-semibold uppercase text-zinc-300">Record Memory</div>
                <input value={memForm.category} onChange={(e) => setMemForm((f) => ({ ...f, category: e.target.value }))} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1" />
                <input required placeholder="Title" value={memForm.title} onChange={(e) => setMemForm((f) => ({ ...f, title: e.target.value }))} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1" />
                <textarea required placeholder="Content (secrets auto-redacted by backend)" value={memForm.content} onChange={(e) => setMemForm((f) => ({ ...f, content: e.target.value }))} rows={4} className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1" />
                <button type="submit" className="w-full rounded-sm border border-surface-border bg-surface-2 py-1.5 hover:bg-zinc-800">SAVE</button>
              </form>
            </div>
          )}

          {tab === 'settings' && settings && (
            <div className="grid gap-4 md:grid-cols-2 font-mono text-xs">
              <div className="space-y-3 border border-surface-border bg-surface-1 p-4">
                <div className="font-semibold uppercase text-zinc-300">Routing & Safety Policies</div>
                <label className="block">
                  <span className="text-zinc-500">Routing Mode</span>
                  <select
                    value={settings.routing_mode}
                    onChange={(e) => void api.updateSettings({ routing_mode: e.target.value }).then(refreshCore)}
                    className="mt-1 w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5"
                  >
                    {routingModes.map((m) => <option key={m} value={m}>{m}</option>)}
                  </select>
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <div>Workers / provider: <strong>{settings.max_workers_per_provider}</strong></div>
                  <div>Retry limit: <strong>{settings.retry_limit}</strong></div>
                  <div>Cooldown (s): <strong>{settings.cooldown_seconds}</strong></div>
                  <div>Deadline (s): <strong>{settings.deadline_seconds}</strong></div>
                </div>
                <div className="flex items-center justify-between border-t border-surface-border pt-3">
                  <span>Paid API Fallback (locked OFF by default)</span>
                  <button
                    type="button"
                    onClick={() => void api.updateSettings({ paid_api_fallback: true }).catch((err) => { notify('info', err instanceof Error ? err.message : String(err)); return refreshCore(); })}
                    className="rounded-sm border border-red-500/40 bg-red-500/10 px-2 py-1 text-[10px] text-red-300"
                  >
                    REQUEST APPROVAL
                  </button>
                </div>
              </div>
              <div className="space-y-2 border border-surface-border bg-surface-1 p-4">
                <div className="font-semibold uppercase text-zinc-300">Approval Queue ({approvals.length})</div>
                {approvals.length === 0 ? <p className="text-zinc-500">No pending approval requests.</p> : approvals.map((a) => (
                  <div key={a.id} className="border border-surface-border bg-surface-0 p-2.5">
                    <div className="flex items-center justify-between gap-2">
                      <strong className="min-w-0 truncate">{a.action}</strong>
                      <span className="shrink-0 text-amber-400">{a.status}</span>
                    </div>
                    <div className="mt-1 text-zinc-400">{a.reason}</div>
                    {a.status === 'pending' && (
                      <div className="mt-2 flex gap-2">
                        <button type="button" onClick={() => void api.decideApproval(a.id, 'approved').then(refreshCore)} className="rounded-sm border border-codex/50 px-2 py-0.5 text-[10px] text-codex">APPROVE</button>
                        <button type="button" onClick={() => void api.decideApproval(a.id, 'denied').then(refreshCore)} className="rounded-sm border border-red-500/50 px-2 py-0.5 text-[10px] text-red-300">DENY</button>
                      </div>
                    )}
                  </div>
                ))}
              </div>
              <form onSubmit={handleRegisterProject} className="space-y-2 border border-surface-border bg-surface-1 p-4 md:col-span-2">
                <div className="font-semibold uppercase text-zinc-300">Register Execution Repository</div>
                <p className="text-zinc-500">Discovered projects are indexed read-only; registering one here makes it a repository NEXUS may create worktrees for.</p>
                <div className="grid gap-2 md:grid-cols-4">
                  <input required value={projForm.id} onChange={(e) => setProjForm((f) => ({ ...f, id: e.target.value }))} placeholder="project-id" className="border border-surface-border bg-surface-0 px-2 py-1.5" />
                  <input required value={projForm.name} onChange={(e) => setProjForm((f) => ({ ...f, name: e.target.value }))} placeholder="Display name" className="border border-surface-border bg-surface-0 px-2 py-1.5" />
                  <input required value={projForm.repo_path} onChange={(e) => setProjForm((f) => ({ ...f, repo_path: e.target.value }))} placeholder="C:\\path\\to\\repo" className="border border-surface-border bg-surface-0 px-2 py-1.5" />
                  <button type="submit" className="border border-surface-border bg-surface-2 px-3 py-1.5 text-zinc-200 hover:bg-zinc-800">REGISTER</button>
                </div>
              </form>
            </div>
          )}

          {tab === 'security' && (
            <div className="space-y-4 font-mono text-xs">
              <div className="border border-surface-border bg-surface-1 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-semibold uppercase text-zinc-200">Windows AppContainer Boundary Verification</div>
                    <div className="mt-1 text-zinc-500">Tests non-admin file ACLs, IPv4/IPv6 loopback block, named pipe block, inherited capability SIDs, and grandchild cmd.exe.</div>
                  </div>
                  <button
                    type="button"
                    disabled={probing}
                    onClick={() => void handleRunProbe()}
                    className="rounded-sm border border-codex/50 bg-codex/10 px-3 py-1.5 text-codex hover:bg-codex/20 disabled:opacity-50"
                  >
                    {probing ? 'RUNNING PROBE...' : 'RUN BOUNDARY SELF-TEST'}
                  </button>
                </div>
                {isolation && (
                  <pre className="mt-3 max-h-60 overflow-auto border border-surface-border bg-surface-0 p-3 text-[11px] text-zinc-300">
                    {JSON.stringify(isolation, null, 2)}
                  </pre>
                )}
                <div className="mt-2 flex items-center gap-1.5 text-[11px] text-amber-300">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  In-container provider authentication remains unverified; production dispatch stays fail-closed.
                </div>
              </div>
              <div className="border border-surface-border bg-surface-1">
                <div className="border-b border-surface-border px-3 py-2 font-semibold text-zinc-300">Audit Log ({audit.length})</div>
                {audit.length === 0 ? <div className="p-3 text-zinc-500">No audit entries yet.</div> : audit.map((a) => (
                  <div key={a.id} className="flex items-start gap-3 border-b border-surface-border/50 px-3 py-1.5">
                    <span className="w-40 shrink-0 text-[10px] text-zinc-500">{a.ts}</span>
                    <span className="w-44 shrink-0 truncate text-antigravity">{a.action}</span>
                    <span className="min-w-0 flex-1 truncate text-zinc-300">{a.target} — {a.detail}</span>
                  </div>
                ))}
              </div>
            </div>
          )}
          </main>

          <ComposerDock
            ref={composer}
            prompt={promptText}
            onPrompt={setPromptText}
            onDispatch={() => void handleDispatch()}
            routingMode={settings?.routing_mode}
            onRoutingMode={(m) => void handleSetRouting(m)}
            projects={composerProjects}
            project={activeProject}
            onProject={setActiveProject}
            dispatchReady={!!status?.dispatch_ready}
            dispatchReason={status?.dispatch_reason ?? 'loading'}
          />
          <LogDrawer events={events} mode={streamMode} open={logOpen} onToggle={() => setLogOpen((v) => !v)} />
        </div>
      </div>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} actions={paletteActions} />
    </div>
    </MotionConfig>
  );
}
