import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertOctagon,
  ArrowRightLeft,
  BarChart3,
  BookOpen,
  CheckCircle2,
  Cpu,
  GitBranch,
  LayoutDashboard,
  Network,
  Pause,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
} from 'lucide-react';
import { api } from './api';
import { PROVIDER_AUTH_COMMAND, PROVIDER_BORDER_TOP, PROVIDER_IDS, isProviderId, nextProvider, providerText } from './providers';
import { FailoverPanel } from './components/FailoverPanel';
import { TaskGraphView } from './components/TaskGraphView';
import type {
  AnalyticsData,
  ApprovalRecord,
  AuditEntry,
  FailoverOverview,
  GitStatus,
  IsolationReport,
  MemoryRecord,
  NexusEvent,
  NexusSettings,
  NexusStatus,
  ProjectRecord,
  ProviderId,
  ReviewRecord,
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
  const [selectedProject, setSelectedProject] = useState<string>('default');
  const [tasks, setTasks] = useState<TaskRecord[]>([]);
  const [selectedTask, setSelectedTask] = useState<TaskRecord | null>(null);
  const [events, setEvents] = useState<NexusEvent[]>([]);
  const [sseState, setSseState] = useState<'connecting' | 'open' | 'error'>('connecting');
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
  const sseRef = useRef<EventSource | null>(null);

  const notify = (kind: 'error' | 'info', text: string) => setBanner({ kind, text });

  const refreshCore = useCallback(async () => {
    try {
      const [st, pj, tk, ev, rv, mm, ap, sg, an, au, iso, fo] = await Promise.all([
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
      ]);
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
      void api.getStatus().then(setStatus).catch(() => undefined);
    }, 5000);
    return () => window.clearInterval(interval);
  }, [refreshCore, refreshGit]);

  useEffect(() => {
    const es = new EventSource('/api/v1/events/stream');
    sseRef.current = es;
    es.onopen = () => setSseState('open');
    es.onerror = () => setSseState('error');
    es.addEventListener('nexus', (evt) => {
      try {
        const parsed = JSON.parse((evt as MessageEvent).data) as NexusEvent;
        setEvents((prev) => {
          if (prev.some((e) => e.id === parsed.id)) return prev;
          return [...prev, parsed].slice(-MAX_EVENTS);
        });
      } catch {
        // ignore malformed event payload
      }
    });
    return () => {
      es.close();
      sseRef.current = null;
    };
  }, []);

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

  const handleMasterPrompt = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!promptText.trim()) return;
    try {
      const res = await api.submitPlan(selectedProject, promptText.trim());
      setPromptText('');
      notify(
        'info',
        `Planned ${res.tasks.length} DAG tasks in coordinator ledger (dispatch remains ${res.dispatch_ready ? 'ready' : `blocked: ${res.dispatch_reason}`}).`
      );
      await refreshCore();
      setTab('graph');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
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

  return (
    <div className="flex h-screen overflow-hidden bg-surface-0 text-zinc-100">
      {/* Left Navigation Rail */}
      <aside className="flex h-full w-56 shrink-0 flex-col border-r border-surface-border bg-surface-1">
        <div className="border-b border-surface-border px-4 py-3">
          <div className="flex items-center justify-between">
            <span className="font-mono text-sm font-bold tracking-[0.2em] text-zinc-100">NEXUS</span>
            <span className="rounded-sm border border-surface-border bg-surface-2 px-1.5 py-0.5 font-mono text-[10px] text-zinc-400">
              v0.3
            </span>
          </div>
          <div className="mt-1 font-mono text-[10px] text-zinc-500">CROSS-PROVIDER ORCHESTRATOR</div>
        </div>
        <nav className="flex-1 space-y-0.5 overflow-y-auto p-2" aria-label="NEXUS navigation">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setTab(item.id);
                  if (item.id === 'git') void refreshGit(selectedProject);
                }}
                className={`flex w-full items-center gap-2.5 rounded-sm px-2.5 py-1.5 text-left text-xs font-medium transition-colors ${
                  active
                    ? 'border border-surface-border bg-surface-2 text-zinc-100'
                    : 'border border-transparent text-zinc-400 hover:bg-surface-2/60 hover:text-zinc-200'
                }`}
              >
                <Icon className="h-3.5 w-3.5 shrink-0" />
                <span className="truncate">{item.label}</span>
              </button>
            );
          })}
        </nav>
        <div className="border-t border-surface-border p-3 font-mono text-[10px] text-zinc-500">
          <div className="flex items-center justify-between">
            <span>SSE STREAM</span>
            <span className={sseState === 'open' ? 'text-codex' : sseState === 'error' ? 'text-red-400' : 'text-amber-400'}>
              {sseState.toUpperCase()}
            </span>
          </div>
          <div className="mt-1 flex items-center justify-between">
            <span>PAID FALLBACK</span>
            <span className={status?.paid_api_fallback ? 'text-red-400' : 'text-codex'}>
              {status?.paid_api_fallback ? 'ON' : 'OFF'}
            </span>
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Top Bar + Emergency Controls */}
        <header className="flex flex-wrap items-center justify-between gap-3 border-b border-surface-border bg-surface-1 px-5 py-2.5">
          <div className="flex items-center gap-3 font-mono text-xs">
            <span
              className={`rounded-sm border px-2 py-0.5 font-semibold ${
                status?.dispatch_ready
                  ? 'border-codex/50 bg-codex/10 text-codex'
                  : 'border-amber-500/50 bg-amber-500/10 text-amber-400'
              }`}
            >
              {status?.dispatch_ready ? 'DISPATCH READY' : `FAIL-CLOSED: ${status?.dispatch_reason ?? 'LOADING'}`}
            </span>
            <span className="text-zinc-500">SOURCE: {status?.source?.toUpperCase() ?? '—'}</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void refreshCore()}
              className="flex items-center gap-1 rounded-sm border border-surface-border bg-surface-2 px-2.5 py-1 font-mono text-[11px] text-zinc-300 hover:text-white"
            >
              <RefreshCw className="h-3 w-3" /> REFRESH
            </button>
            <button
              type="button"
              onClick={() => void handleControl('pause')}
              className="flex items-center gap-1 rounded-sm border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 font-mono text-[11px] text-amber-300 hover:bg-amber-500/20"
            >
              <Pause className="h-3 w-3" /> PAUSE
            </button>
            <button
              type="button"
              onClick={() => void handleControl('resume')}
              className="flex items-center gap-1 rounded-sm border border-codex/40 bg-codex/10 px-2.5 py-1 font-mono text-[11px] text-codex hover:bg-codex/20"
            >
              <Play className="h-3 w-3" /> RESUME
            </button>
            <button
              type="button"
              onClick={() => void handleControl('stop')}
              className="flex items-center gap-1 rounded-sm border border-red-500/50 bg-red-500/10 px-2.5 py-1 font-mono text-[11px] font-semibold text-red-400 hover:bg-red-500/20"
            >
              <AlertOctagon className="h-3 w-3" /> E-STOP
            </button>
          </div>
        </header>

        {banner && (
          <div
            role="status"
            className={`flex items-center justify-between border-b px-5 py-2 font-mono text-xs ${
              banner.kind === 'error'
                ? 'border-red-500/30 bg-red-500/10 text-red-300'
                : 'border-codex/30 bg-codex/10 text-codex'
            }`}
          >
            <span>{banner.text}</span>
            <button type="button" onClick={() => setBanner(null)} className="text-[10px] underline">
              DISMISS
            </button>
          </div>
        )}

        <main className="flex-1 overflow-y-auto p-5">
          {tab === 'mission' && (
            <div className="space-y-5">
              <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
                {[
                  { label: 'TOTAL TASKS', val: status?.task_counts.total ?? 0 },
                  { label: 'VERIFIED DONE', val: status?.task_counts.done ?? 0 },
                  { label: 'RUNNING', val: status?.task_counts.running ?? 0 },
                  { label: 'QUEUED', val: status?.task_counts.queued ?? 0 },
                  { label: 'PENDING APPROVALS', val: status?.pending_approvals ?? 0 },
                ].map((k) => (
                  <div key={k.label} className="border border-surface-border bg-surface-1 p-3">
                    <div className="font-mono text-[10px] text-zinc-500">{k.label}</div>
                    <div className="mt-1 font-mono text-2xl font-semibold text-zinc-100">{k.val}</div>
                  </div>
                ))}
              </div>

              <div className="grid gap-4 lg:grid-cols-3">
                <form onSubmit={handleMasterPrompt} className="border border-surface-border bg-surface-1 p-4 lg:col-span-2">
                  <div className="mb-2 flex items-center justify-between">
                    <h2 className="font-mono text-xs font-semibold uppercase tracking-wider text-zinc-200">
                      Master Prompt → Deterministic DAG Planner
                    </h2>
                    <select
                      aria-label="Select project"
                      value={selectedProject}
                      onChange={(e) => setSelectedProject(e.target.value)}
                      className="rounded-sm border border-surface-border bg-surface-0 px-2 py-1 font-mono text-xs text-zinc-200"
                    >
                      <option value="default">default</option>
                      {projects.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.id} ({p.name})
                        </option>
                      ))}
                    </select>
                  </div>
                  <textarea
                    value={promptText}
                    onChange={(e) => setPromptText(e.target.value)}
                    placeholder="Describe the project feature or task to decompose into parallel Claude + Codex + Antigravity slices..."
                    rows={4}
                    className="w-full rounded-sm border border-surface-border bg-surface-0 p-2.5 font-mono text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-zinc-500 focus:outline-none"
                  />
                  <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                    <span className="font-mono text-[10px] text-zinc-500">
                      Decomposes deterministically with zero model tokens. Execution remains blocked until isolation & in-container auth pass.
                    </span>
                    <button
                      type="submit"
                      className="rounded-sm border border-antigravity/50 bg-antigravity/15 px-3 py-1.5 font-mono text-xs font-medium text-blue-300 hover:bg-antigravity/25"
                    >
                      PLAN DAG
                    </button>
                  </div>
                </form>

                <form onSubmit={handleRegisterProject} className="border border-surface-border bg-surface-1 p-4">
                  <h2 className="mb-2 font-mono text-xs font-semibold uppercase tracking-wider text-zinc-200">
                    Register Repository
                  </h2>
                  <div className="space-y-2">
                    <input
                      required
                      value={projForm.id}
                      onChange={(e) => setProjForm((f) => ({ ...f, id: e.target.value }))}
                      placeholder="project-id"
                      className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5 font-mono text-xs"
                    />
                    <input
                      required
                      value={projForm.name}
                      onChange={(e) => setProjForm((f) => ({ ...f, name: e.target.value }))}
                      placeholder="Display name"
                      className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5 font-mono text-xs"
                    />
                    <input
                      required
                      value={projForm.repo_path}
                      onChange={(e) => setProjForm((f) => ({ ...f, repo_path: e.target.value }))}
                      placeholder="C:\path\to\repo"
                      className="w-full rounded-sm border border-surface-border bg-surface-0 px-2 py-1.5 font-mono text-xs"
                    />
                    <button
                      type="submit"
                      className="w-full rounded-sm border border-surface-border bg-surface-2 px-3 py-1.5 font-mono text-xs text-zinc-200 hover:bg-zinc-800"
                    >
                      REGISTER
                    </button>
                  </div>
                </form>
              </div>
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
            />
          )}

          {tab === 'graph' && (
            <div className="grid gap-4 lg:grid-cols-3">
              <div className="lg:col-span-2">
                <TaskGraphView tasks={tasks} selectedId={selectedTask?.id ?? null} onSelect={setSelectedTask} />
              </div>
              <div className="border border-surface-border bg-surface-1 p-4 font-mono text-xs">
                <h3 className="font-semibold uppercase tracking-wider text-zinc-300">Task Inspector</h3>
                {!selectedTask ? (
                  <p className="mt-3 text-zinc-500">Select a node in the dependency graph to inspect details, reassign, or cancel.</p>
                ) : (
                  <div className="mt-3 space-y-2">
                    <div className="font-bold text-zinc-100">{selectedTask.id}</div>
                    <div className="text-zinc-400">{selectedTask.objective}</div>
                    <div>Status: <span className="text-zinc-100">{selectedTask.status}</span></div>
                    <div>Provider: <span className={providerText(selectedTask.provider)}>{selectedTask.provider}</span></div>
                    <div>Allowed paths: <span className="text-zinc-300">{selectedTask.allowed_paths.join(', ') || 'none'}</span></div>
                    <div>Deps: <span className="text-zinc-300">{selectedTask.dependencies.join(', ') || 'none'}</span></div>
                    <div>Routing: <span className="text-zinc-400">{selectedTask.routing_reason || 'n/a'}</span></div>
                    <div className="flex gap-2 pt-2">
                      <button
                        type="button"
                        onClick={() =>
                          void api
                            .reassignTask(
                              selectedTask.id,
                              nextProvider(selectedTask.provider),
                              'manual reassignment from Task Graph'
                            )
                            .then((t) => {
                              setSelectedTask(t);
                              return refreshCore();
                            })
                        }
                        className="rounded-sm border border-surface-border bg-surface-2 px-2.5 py-1 text-[11px] hover:bg-zinc-800"
                      >
                        SWAP PROVIDER
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void api.cancelTask(selectedTask.id).then((t) => {
                            setSelectedTask(t);
                            return refreshCore();
                          })
                        }
                        className="rounded-sm border border-red-500/40 bg-red-500/10 px-2.5 py-1 text-[11px] text-red-300 hover:bg-red-500/20"
                      >
                        CANCEL
                      </button>
                    </div>
                  </div>
                )}
              </div>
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
                  void api.createMemory({ project_id: selectedProject, ...memForm }).then(() => {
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
      </div>
    </div>
  );
}
