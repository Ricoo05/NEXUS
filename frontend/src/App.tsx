import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ExternalLink, PanelLeftOpen, PanelRightOpen, Search, X } from 'lucide-react';
import { API_BASE, api } from './api';
import { authFetch, fetchAuthStatus, logoutSession, subscribeAuthRequired } from './auth';
import { TOOL_REQUESTED_EVENT } from './plugins';
import { AuthDialog } from './components/AuthDialog';
import { CommandPalette } from './components/CommandPalette';
import { Composer } from './components/Composer';
import { RightDrawer, type DrawerTab } from './components/RightDrawer';
import { ALL_PROJECTS, Sidebar } from './components/Sidebar';
import { SyncAgentsModal } from './components/SyncAgentsModal';
import { ThreadCanvas } from './components/ThreadCanvas';
import { useEventStream } from './hooks/useEventStream';
import { DEFAULT_COMPOSER_CONFIG, DEFAULT_MODELS } from './models';
import { PROVIDER_IDS } from './providers';
import type {
  AuthCheckReport,
  FailoverOverview,
  GitStatus,
  IsolationReport,
  NexusEvent,
  NexusStatus,
  ProjectManifest,
  ProviderId,
} from './types';
import {
  cancelThreadMessage,
  checkThreadTopic,
  createThread,
  deleteThread,
  fetchModelCatalog,
  fetchThreadMessages,
  fetchThreads,
  saveLocalThread,
  sendThreadPrompt,
} from './v2Api';
import type { ComposerConfig, FileDiffCard, ModelOption, ProviderExecutionMode, ProviderSelection, ThreadMessage, ThreadRecord, TopicCheckResult } from './v2Types';
import { safeLocalPath } from './safeUrl';

const MAX_EVENTS = 500;
const PROVIDER_ENABLED_KEY = 'nexus.v2.provider_enabled.v1';

function readSavedEnabled(): Partial<Record<ProviderId, boolean>> {
  try {
    const raw = window.localStorage.getItem(PROVIDER_ENABLED_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === 'object' ? (parsed as Partial<Record<ProviderId, boolean>>) : {};
  } catch {
    return {};
  }
}

function saveEnabledPrefs(providers: Record<ProviderId, ProviderSelection>): void {
  try {
    window.localStorage.setItem(
      PROVIDER_ENABLED_KEY,
      JSON.stringify({
        claude: providers.claude.enabled,
        antigravity: providers.antigravity.enabled,
        codex: providers.codex.enabled,
      })
    );
  } catch {
    // ignore storage errors
  }
}

function applySavedEnabled(
  base: Record<ProviderId, ProviderSelection>,
  saved: Partial<Record<ProviderId, boolean>>
): Record<ProviderId, ProviderSelection> {
  return {
    claude: { ...base.claude, enabled: typeof saved.claude === 'boolean' ? saved.claude : base.claude.enabled },
    antigravity: { ...base.antigravity, enabled: typeof saved.antigravity === 'boolean' ? saved.antigravity : base.antigravity.enabled },
    codex: { ...base.codex, enabled: typeof saved.codex === 'boolean' ? saved.codex : base.codex.enabled },
  };
}

export function App() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<DrawerTab>('failover');
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [syncTarget, setSyncTarget] = useState<ProjectManifest | null>(null);

  const [status, setStatus] = useState<NexusStatus | null>(null);
  const [projects, setProjects] = useState<ProjectManifest[]>([]);
  const [totalProjects, setTotalProjects] = useState(0);
  const [activeProjectId, setActiveProjectId] = useState<string>(ALL_PROJECTS);
  const [rescanning, setRescanning] = useState(false);

  const [catalog, setCatalog] = useState<ModelOption[]>(DEFAULT_MODELS);
  const [catalogSource, setCatalogSource] = useState<'live_api' | 'default_catalog'>('default_catalog');
  const [executionModes, setExecutionModes] = useState<Record<ProviderId, ProviderExecutionMode>>({
    claude: 'local_cli',
    antigravity: 'local_cli',
    codex: 'local_cli',
  });
  const [presetsOverride, setPresetsOverride] = useState<Partial<Record<'fast' | 'balanced' | 'max_intelligence', Record<ProviderId, ProviderSelection>>>>({});
  const [threads, setThreads] = useState<ThreadRecord[]>([]);
  const [activeThreadId, setActiveThreadId] = useState<string | null>(null);
  const [composerText, setComposerText] = useState('');
  const [composerConfig, setComposerConfig] = useState<ComposerConfig>(() => ({
    ...DEFAULT_COMPOSER_CONFIG,
    providers: applySavedEnabled(DEFAULT_COMPOSER_CONFIG.providers, readSavedEnabled()),
  }));
  const [sending, setSending] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const activeRunRef = useRef<{ threadId: string; messageId?: string } | null>(null);

  const [gitStatus, setGitStatus] = useState<GitStatus | null>(null);
  const [selectedDiff, setSelectedDiff] = useState<FileDiffCard | null>(null);
  const [failover, setFailover] = useState<FailoverOverview | null>(null);
  const [providerOrder, setProviderOrder] = useState<ProviderId[]>([...PROVIDER_IDS]);
  const [freshChatPerTopic, setFreshChatPerTopic] = useState(true);
  const [topicShiftHint, setTopicShiftHint] = useState<TopicCheckResult | null>(null);
  const [keepContextOnce, setKeepContextOnce] = useState(false);
  const [gateExamUrl, setGateExamUrl] = useState<string | null>(null);
  const [authReports, setAuthReports] = useState<Record<string, AuthCheckReport>>({});
  const [isolation, setIsolation] = useState<IsolationReport | null>(null);
  const [probing, setProbing] = useState(false);
  const [events, setEvents] = useState<NexusEvent[]>([]);
  const [toast, setToast] = useState<{ kind: 'info' | 'error'; text: string } | null>(null);
  const [authReady, setAuthReady] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [authenticated, setAuthenticated] = useState(true);
  const [authEpoch, setAuthEpoch] = useState(0);

  const isUnlocked = authReady && (!authRequired || authenticated);
  const authDialogOpen = authReady && authRequired && !authenticated;

  const notify = useCallback((kind: 'info' | 'error', text: string) => {
    setToast({ kind, text });
  }, []);

  const streamMode = useEventStream(setEvents, MAX_EVENTS, isUnlocked, authEpoch);

  useEffect(() => {
    let cancelled = false;
    void fetchAuthStatus().then((st) => {
      if (cancelled) return;
      setAuthRequired(st.auth_required);
      setAuthenticated(st.authenticated);
      setAuthReady(true);
    });
    const unsubscribe = subscribeAuthRequired(() => {
      setAuthRequired(true);
      setAuthenticated(false);
      setAuthReady(true);
    });
    return () => {
      cancelled = true;
      unsubscribe();
    };
  }, []);

  const refreshCore = useCallback(async () => {
    const [st, fo, sg, ev, ar, pi] = await Promise.allSettled([
      api.getStatus(),
      api.getFailoverOverview(),
      api.getSettings(),
      api.getEvents(0),
      api.getAuthReports(),
      api.getProjectIndex(),
    ]);
    if (st.status === 'fulfilled') setStatus(st.value);
    if (fo.status === 'fulfilled') setFailover(fo.value);
    if (sg.status === 'fulfilled') {
      const ord = sg.value.effective_provider_order ?? sg.value.settings.provider_order;
      if (ord?.length) setProviderOrder(ord.filter((p): p is ProviderId => (PROVIDER_IDS as readonly string[]).includes(p)));
      if (typeof sg.value.settings.fresh_chat_per_topic === 'boolean') {
        setFreshChatPerTopic(sg.value.settings.fresh_chat_per_topic);
      }
    }
    if (ev.status === 'fulfilled') setEvents(ev.value.events);
    if (ar.status === 'fulfilled') setAuthReports(ar.value.reports ?? {});
    if (pi.status === 'fulfilled') {
      setProjects(pi.value.projects);
      setTotalProjects(pi.value.total);
    }
  }, []);

  const refreshGit = useCallback(async (projectId?: string) => {
    try {
      const target = projectId && projectId !== ALL_PROJECTS ? projectId : undefined;
      setGitStatus(await api.getGitStatus(target));
    } catch {
      setGitStatus(null);
    }
  }, []);

  useEffect(() => {
    if (!isUnlocked) return;
    void refreshCore();
    void fetchModelCatalog().then((res) => {
      setCatalog(res.models);
      setCatalogSource(res.source);
      setExecutionModes(res.executionModes);
      setPresetsOverride(res.presets);
      if (res.source === 'live_api' && res.presets.balanced) {
        const saved = readSavedEnabled();
        setComposerConfig((prev) => ({
          ...prev,
          preset: 'balanced',
          providers: applySavedEnabled({ ...res.presets.balanced! }, saved),
        }));
      }
    });
    void fetchThreads().then((res) => {
      setThreads(res.threads);
      if (res.threads.length > 0) {
        const first = res.threads[0];
        setActiveThreadId(first.id);
        if (first.source === 'live_api' && first.messages.length === 0) {
          void fetchThreadMessages(first.id).then((msgs) => {
            if (msgs) setThreads((prev) => prev.map((t) => (t.id === first.id ? { ...t, messages: msgs } : t)));
          });
        }
      }
    });
  }, [refreshCore, isUnlocked, authEpoch]);

  // Poll cheap /health until background AppContainer startup completes, then refresh status & catalog once.
  useEffect(() => {
    if (!isUnlocked) return;
    let cancelled = false;
    let attempts = 0;
    let timer: number | undefined;
    const tick = async () => {
      attempts += 1;
      try {
        const res = await fetch(`${API_BASE}/health`);
        if (res.ok) {
          const h = (await res.json()) as { startup_complete?: boolean };
          if (h.startup_complete) {
            if (!cancelled) {
              await refreshCore();
              const cat = await fetchModelCatalog();
              if (!cancelled) {
                setCatalog(cat.models);
                setCatalogSource(cat.source);
                setExecutionModes(cat.executionModes);
                setPresetsOverride(cat.presets);
              }
            }
            return;
          }
        }
      } catch {
        // retry while server boots
      }
      if (!cancelled && attempts < 20) {
        timer = window.setTimeout(() => void tick(), 1000);
      }
    };
    timer = window.setTimeout(() => void tick(), 1000);
    return () => {
      cancelled = true;
      if (timer !== undefined) window.clearTimeout(timer);
    };
  }, [refreshCore, isUnlocked, authEpoch]);

  // Native single-window lifecycle: heartbeat while open, send closing beacon on pagehide/beforeunload.
  useEffect(() => {
    if (!isUnlocked) return;
    const clientId =
      typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `tab-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const beat = () => {
      void authFetch('/api/lifecycle/heartbeat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ client_id: clientId }),
        keepalive: true,
      }).catch(() => {});
    };
    const closing = () => {
      const payload = JSON.stringify({ client_id: clientId });
      try {
        if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
          navigator.sendBeacon(`${API_BASE}/api/lifecycle/closing`, new Blob([payload], { type: 'application/json' }));
          return;
        }
      } catch {
        // fallback below
      }
      void authFetch('/api/lifecycle/closing', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payload,
        keepalive: true,
        skipAuthNotify: true,
      }).catch(() => {});
    };
    beat();
    const interval = window.setInterval(beat, 4000);
    window.addEventListener('pagehide', closing);
    window.addEventListener('beforeunload', closing);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener('pagehide', closing);
      window.removeEventListener('beforeunload', closing);
    };
  }, [isUnlocked, authEpoch]);

  useEffect(() => {
    if (drawerOpen && drawerTab === 'diffs') void refreshGit(activeProjectId);
  }, [drawerOpen, drawerTab, activeProjectId, refreshGit]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'b') {
        e.preventDefault();
        setSidebarCollapsed((v) => !v);
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'n') {
        e.preventDefault();
        setActiveThreadId(null);
      } else if (e.key === 'Escape' && drawerOpen) {
        setDrawerOpen(false);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [drawerOpen]);

  const activeThread = useMemo(() => threads.find((t) => t.id === activeThreadId) ?? null, [threads, activeThreadId]);

  useEffect(() => {
    setKeepContextOnce(false);
    setTopicShiftHint(null);
  }, [activeThreadId]);

  useEffect(() => {
    if (!isUnlocked) {
      setGateExamUrl(null);
      return;
    }
    let cancelled = false;
    const targetProject =
      activeProjectId !== ALL_PROJECTS
        ? activeProjectId
        : activeThread?.projectId && activeThread.projectId !== ALL_PROJECTS
        ? activeThread.projectId
        : ALL_PROJECTS;
    void api
      .getExamCatalog(targetProject)
      .then((res) => {
        if (cancelled) return;
        if (res?.available) {
          const raw = safeLocalPath(res.url, '/exams/');
          setGateExamUrl(`${API_BASE}${raw}`);
        } else {
          setGateExamUrl(null);
        }
      })
      .catch(() => {
        if (!cancelled) setGateExamUrl(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeProjectId, activeThread?.projectId, isUnlocked, authEpoch]);

  useEffect(() => {
    const trimmed = composerText.trim();
    const words = trimmed ? trimmed.split(/\s+/).filter(Boolean).length : 0;
    if (
      sending ||
      !freshChatPerTopic ||
      keepContextOnce ||
      !activeThread ||
      activeThread.source !== 'live_api' ||
      activeThread.messages.length === 0 ||
      words < 6
    ) {
      setTopicShiftHint(null);
      return;
    }
    let cancelled = false;
    const targetProject = activeProjectId !== ALL_PROJECTS ? activeProjectId : undefined;
    const timer = window.setTimeout(() => {
      void checkThreadTopic(activeThread.id, trimmed, targetProject).then((res) => {
        if (cancelled) return;
        if (res && res.enabled && res.shift) setTopicShiftHint(res);
        else setTopicShiftHint(null);
      });
    }, 400);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [composerText, activeThread, activeProjectId, freshChatPerTopic, keepContextOnce, sending]);
  const activeProject = useMemo(
    () => projects.find((p) => p.project_id === activeProjectId) ?? null,
    [projects, activeProjectId]
  );
  const activeProjectName = activeProject?.name ?? (activeProjectId === ALL_PROJECTS ? 'All Projects' : activeProjectId);

  const upsertThread = useCallback((updated: ThreadRecord) => {
    setThreads((prev) => {
      const rest = prev.filter((t) => t.id !== updated.id);
      return [updated, ...rest];
    });
    if (updated.source === 'local') saveLocalThread(updated);
  }, []);

  const handleSend = async (overrideText?: string, simulate = false) => {
    const text = (overrideText ?? composerText).trim();
    if (!text || sending) return;
    const sendWithKeepContext = keepContextOnce;
    setKeepContextOnce(false);
    setTopicShiftHint(null);
    if (!overrideText) setComposerText('');
    setSending(true);
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      let thread = activeThread;
      if (!thread) {
        const title = text.length > 48 ? `${text.slice(0, 48)}…` : text;
        thread = await createThread(activeProjectId, title, composerConfig.mode);
        setActiveThreadId(thread.id);
      }
      const userMsg: ThreadMessage = {
        id: `usr-${Date.now()}`,
        role: 'user',
        content: text,
        createdAt: new Date().toISOString(),
        mode: composerConfig.mode,
        projectId: activeProjectId,
      };
      const withUser: ThreadRecord = {
        ...thread,
        updatedAt: userMsg.createdAt,
        messages: [...thread.messages, userMsg],
      };
      upsertThread(withUser);
      activeRunRef.current = { threadId: withUser.id };

      const finalAssistant = await sendThreadPrompt(
        withUser,
        text,
        composerConfig,
        {
          onReplacePlaceholder: (oldId, newMsg) => {
            const nextMsgs = withUser.messages.some((m) => m.id === oldId)
              ? withUser.messages.map((m) => (m.id === oldId ? newMsg : m))
              : [...withUser.messages, newMsg];
            withUser.messages = nextMsgs;
            upsertThread({ ...withUser, messages: [...nextMsgs], updatedAt: new Date().toISOString() });
          },
          onMessageIdAssigned: (mid) => {
            activeRunRef.current = { threadId: withUser.id, messageId: mid };
          },
          onAssistantUpdate: (partial) => {
            const existingIdx = withUser.messages.findIndex((m) => m.id === partial.id);
            const nextMsgs =
              existingIdx >= 0
                ? withUser.messages.map((m) => (m.id === partial.id ? partial : m))
                : [...withUser.messages, partial];
            withUser.messages = nextMsgs;
            upsertThread({ ...withUser, messages: [...nextMsgs], updatedAt: new Date().toISOString() });
          },
        },
        { simulate, signal: controller.signal, keepContext: sendWithKeepContext }
      );

      const finalMsgs = withUser.messages.some((m) => m.id === finalAssistant.id)
        ? withUser.messages.map((m) => (m.id === finalAssistant.id ? finalAssistant : m))
        : [...withUser.messages, finalAssistant];
      upsertThread({ ...withUser, messages: finalMsgs, updatedAt: new Date().toISOString() });
      void refreshCore();
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    } finally {
      activeRunRef.current = null;
      abortRef.current = null;
      setSending(false);
    }
  };

  const handleStop = () => {
    const run = activeRunRef.current;
    if (run) void cancelThreadMessage(run.threadId, run.messageId);
    abortRef.current?.abort();
  };

  const handleRescan = async () => {
    setRescanning(true);
    try {
      const report = await api.rescanProjects();
      await refreshCore();
      notify('info', `Indexed ${report.total_projects} projects in ${report.duration_ms}ms.`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    } finally {
      setRescanning(false);
    }
  };

  const handleDeleteThread = async (id: string) => {
    await deleteThread(id);
    setThreads((prev) => prev.filter((t) => t.id !== id));
    if (activeThreadId === id) setActiveThreadId(null);
  };

  const handleReorderProviders = async (next: ProviderId[]) => {
    const prev = providerOrder;
    setProviderOrder(next);
    try {
      await api.updateSettings({ provider_order: next });
      await refreshCore();
      notify('info', `Failover order: ${next.join(' → ')}`);
    } catch (err) {
      setProviderOrder(prev);
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleToggleAutoFailover = async () => {
    try {
      const next = !(failover?.auto_failover ?? true);
      await api.updateSettings({ auto_failover: next });
      await refreshCore();
      notify('info', `Auto failover ${next ? 'enabled' : 'disabled'}.`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleToggleFreshChatPerTopic = async () => {
    const next = !freshChatPerTopic;
    setFreshChatPerTopic(next);
    if (!next) setTopicShiftHint(null);
    try {
      await api.updateSettings({ fresh_chat_per_topic: next });
      await refreshCore();
      notify('info', `Fresh chat per topic ${next ? 'enabled' : 'disabled'}.`);
    } catch (err) {
      setFreshChatPerTopic(!next);
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleStartFreshThreadFromHint = async () => {
    const text = composerText.trim();
    const project = activeThread?.projectId ?? activeProjectId;
    const title = text.length > 48 ? `${text.slice(0, 48)}…` : (text || 'New topic');
    try {
      const created = await createThread(project, title, composerConfig.mode);
      setThreads((prev) => [created, ...prev.filter((t) => t.id !== created.id)]);
      setActiveThreadId(created.id);
      setTopicShiftHint(null);
      setKeepContextOnce(false);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleKeepHere = () => {
    setKeepContextOnce(true);
    setTopicShiftHint(null);
  };

  const handleMoveToNewThread = async (promptText: string, assistantMsg: ThreadMessage) => {
    const proj = assistantMsg.projectId ?? activeThread?.projectId ?? activeProjectId;
    const title = promptText.trim().length > 48 ? `${promptText.trim().slice(0, 48)}…` : (promptText.trim() || 'New topic');
    try {
      const created = await createThread(proj, title, assistantMsg.mode ?? composerConfig.mode);
      const movedUser: ThreadMessage = {
        id: `${assistantMsg.id}-user`,
        role: 'user',
        content: promptText,
        createdAt: assistantMsg.createdAt,
        mode: assistantMsg.mode,
        projectId: proj,
      };
      const movedAsst: ThreadMessage = { ...assistantMsg, topic: undefined };
      upsertThread({
        ...created,
        messages: [movedUser, movedAsst],
        messageCount: 1,
        updatedAt: new Date().toISOString(),
      });
      setActiveThreadId(created.id);
      notify('info', `Moved topic to new thread "${title}".`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleRunAuthCheck = async () => {
    try {
      const res = await api.runAuthCheck();
      setAuthReports(res.reports ?? {});
      notify('info', 'Zero-token AppContainer auth check finished.');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const handleRunIsolationProbe = async () => {
    setProbing(true);
    try {
      setIsolation(await api.getIsolationStatus(true));
      notify('info', 'AppContainer boundary self-test completed.');
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    } finally {
      setProbing(false);
    }
  };

  const handleGlobalControl = async (action: 'pause' | 'resume' | 'estop') => {
    try {
      if (action === 'pause') await api.pauseAll();
      else if (action === 'resume') await api.resumeAll();
      else await api.emergencyStop();
      await refreshCore();
      notify('info', action === 'estop' ? 'Emergency stop engaged.' : `Execution ${action}d.`);
    } catch (err) {
      notify('error', err instanceof Error ? err.message : String(err));
    }
  };

  const openDrawerTab = (tab: DrawerTab) => {
    setDrawerTab(tab);
    setDrawerOpen(true);
  };

  useEffect(() => {
    // A model asked for a tool: surface the approval card right away. Nothing has run.
    const show = () => {
      setDrawerTab('plugins');
      setDrawerOpen(true);
    };
    window.addEventListener(TOOL_REQUESTED_EVENT, show);
    return () => window.removeEventListener(TOOL_REQUESTED_EVENT, show);
  }, []);

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-transparent text-zinc-100">
      {/* Left Collapsible Sidebar */}
      <Sidebar
        collapsed={sidebarCollapsed}
        onCollapse={() => setSidebarCollapsed(true)}
        projects={projects}
        totalProjects={totalProjects}
        activeProjectId={activeProjectId}
        onSelectProject={(id) => {
          setActiveProjectId(id);
          if (drawerOpen && drawerTab === 'diffs') void refreshGit(id);
        }}
        onRescan={() => void handleRescan()}
        rescanning={rescanning}
        onOpenSyncModal={(p) => setSyncTarget(p)}
        threads={threads}
        activeThreadId={activeThreadId}
        onNewThread={() => setActiveThreadId(null)}
        onSelectThread={(id) => {
          setActiveThreadId(id);
          const found = threads.find((t) => t.id === id);
          if (found?.source === 'live_api' && found.messages.length === 0) {
            void fetchThreadMessages(id).then((msgs) => {
              if (msgs) setThreads((prev) => prev.map((t) => (t.id === id ? { ...t, messages: msgs } : t)));
            });
          }
        }}
        onDeleteThread={(id) => void handleDeleteThread(id)}
        providers={failover?.providers ?? status?.providers ?? []}
        onOpenStatusDrawer={() => openDrawerTab('failover')}
      />

      {/* Main Center Column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Quiet 44px Header */}
        <header className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-white/[0.06] px-4">
          <div className="flex min-w-0 items-center gap-2">
            {sidebarCollapsed && (
              <button
                type="button"
                onClick={() => setSidebarCollapsed(false)}
                title="Expand sidebar (Ctrl+B)"
                aria-label="Expand sidebar"
                className="rounded-md p-1.5 text-zinc-400 transition-colors hover:bg-white/5 hover:text-zinc-100"
              >
                <PanelLeftOpen className="h-4 w-4" />
              </button>
            )}
            <span className="truncate text-[13px] font-medium text-zinc-200">
              {activeThread?.title ?? 'New Thread'}
            </span>
            <span className="hidden shrink-0 rounded-full border border-nx-line2 bg-nx-raised px-2 py-0.5 font-mono text-[10.5px] text-zinc-400 sm:inline">
              @{activeProjectName}
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            {gateExamUrl && (
              <a
                href={gateExamUrl}
                target="_blank"
                rel="noopener noreferrer"
                title="Open GATE exams in new window"
                className="inline-flex items-center gap-1 rounded-md border border-nx-line2 bg-nx-raised px-2 py-1 text-[11px] font-medium text-zinc-200 transition-colors hover:border-nx-line3 hover:bg-nx-hover"
              >
                <span>GATE</span>
                <ExternalLink className="h-3 w-3 text-zinc-400" />
              </a>
            )}
            {status && !status.dispatch_ready && (
              <button
                type="button"
                onClick={() => openDrawerTab('security')}
                className="hidden items-center rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] text-amber-300 transition-colors hover:bg-amber-500/15 sm:inline-flex"
              >
                FAIL-CLOSED
              </button>
            )}
            <button
              type="button"
              onClick={() => setPaletteOpen(true)}
              title="Command palette (Ctrl+K)"
              aria-label="Open command palette"
              className="inline-flex items-center gap-1.5 rounded-md border border-nx-line2 bg-nx-raised px-2 py-1 text-[11px] text-zinc-400 transition-colors hover:border-nx-line3 hover:text-zinc-200"
            >
              <Search className="h-3 w-3" />
              <span className="hidden sm:inline">Ctrl+K</span>
            </button>
            <button
              type="button"
              onClick={() => setDrawerOpen((v) => !v)}
              title="Toggle inspector drawer"
              aria-label="Toggle inspector drawer"
              className={`rounded-md p-1.5 transition-colors ${
                drawerOpen ? 'bg-white/10 text-zinc-100' : 'text-zinc-400 hover:bg-white/5 hover:text-zinc-100'
              }`}
            >
              <PanelRightOpen className="h-4 w-4" />
            </button>
          </div>
        </header>

        {/* Quiet Inline Toast */}
        {toast && (
          <div className="mx-auto mt-2 flex w-full max-w-[860px] items-center justify-between px-4">
            <div
              className={`flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-1.5 text-xs ${
                toast.kind === 'error'
                  ? 'border-red-500/30 bg-red-500/10 text-red-200'
                  : 'border-nx-line2 bg-nx-raised text-zinc-300'
              }`}
            >
              <span className="truncate">{toast.text}</span>
              <button
                type="button"
                onClick={() => setToast(null)}
                aria-label="Dismiss notification"
                className="shrink-0 text-zinc-400 hover:text-zinc-200"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )}

        {/* Thread Canvas */}
        <ThreadCanvas
          messages={activeThread?.messages ?? []}
          catalog={catalog}
          activeProjectName={activeProjectName}
          onUseStarter={(t) => setComposerText(t)}
          onOpenDiffInDrawer={(d) => {
            setSelectedDiff(d);
            openDrawerTab('diffs');
          }}
          onRetrySimulated={(prompt) => void handleSend(prompt, true)}
          onMoveToNewThread={(promptText, assistantMsg) => void handleMoveToNewThread(promptText, assistantMsg)}
        />

        {/* Sleek Bottom Composer */}
        <Composer
          value={composerText}
          onChange={(next) => {
            setComposerText(next);
            if (!next.trim()) {
              setTopicShiftHint(null);
              setKeepContextOnce(false);
            }
          }}
          onSend={() => void handleSend()}
          onStop={handleStop}
          sending={sending}
          config={composerConfig}
          onConfigChange={(next) => {
            saveEnabledPrefs(next.providers);
            setComposerConfig(next);
          }}
          catalog={catalog}
          catalogSource={catalogSource}
          executionModes={executionModes}
          presetsOverride={presetsOverride}
          providersStatus={failover?.providers ?? status?.providers ?? []}
          projects={projects}
          activeProjectId={activeProjectId}
          onSelectProject={setActiveProjectId}
          topicShiftHint={topicShiftHint}
          onStartFreshThread={() => void handleStartFreshThreadFromHint()}
          onKeepHere={handleKeepHere}
        />
      </div>

      {/* Right Slide-Over Drawer (Closed by Default) */}
      <RightDrawer
        open={drawerOpen}
        tab={drawerTab}
        onTabChange={setDrawerTab}
        onClose={() => setDrawerOpen(false)}
        status={status}
        gitStatus={gitStatus}
        selectedDiff={selectedDiff}
        onRefreshGit={() => void refreshGit(activeProjectId)}
        failover={failover}
        providerOrder={providerOrder}
        onReorderProviders={handleReorderProviders}
        onToggleAutoFailover={handleToggleAutoFailover}
        freshChatPerTopic={freshChatPerTopic}
        onToggleFreshChatPerTopic={handleToggleFreshChatPerTopic}
        onPauseProvider={async (id) => {
          await api.pauseProvider(id);
          await refreshCore();
        }}
        onResumeProvider={async (id) => {
          await api.resumeProvider(id);
          await refreshCore();
        }}
        authReports={authReports}
        onRunAuthCheck={handleRunAuthCheck}
        isolation={isolation}
        onRunIsolationProbe={handleRunIsolationProbe}
        probing={probing}
        events={events}
        streamMode={streamMode}
        onGlobalControl={handleGlobalControl}
        onNotify={notify}
        authRequired={authRequired}
        onSignOut={async () => {
          await logoutSession();
          setDrawerOpen(false);
          setAuthRequired(true);
          setAuthenticated(false);
          notify('info', 'Signed out of NEXUS session.');
        }}
      />

      {/* Lightweight Ctrl+K Palette */}
      <CommandPalette
        open={paletteOpen}
        onClose={() => setPaletteOpen(false)}
        projects={projects.map((p) => ({ id: p.project_id, label: p.name, origin: p.origin_source }))}
        threads={threads}
        onNewThread={() => setActiveThreadId(null)}
        onSelectThread={(id) => {
          setActiveThreadId(id);
          const found = threads.find((t) => t.id === id);
          if (found?.source === 'live_api' && found.messages.length === 0) {
            void fetchThreadMessages(id).then((msgs) => {
              if (msgs) setThreads((prev) => prev.map((t) => (t.id === id ? { ...t, messages: msgs } : t)));
            });
          }
        }}
        onSelectProject={(id) => setActiveProjectId(id)}
        onSelectMode={(mode) => setComposerConfig((c) => ({ ...c, mode }))}
        onOpenDrawer={openDrawerTab}
        onRescan={() => void handleRescan()}
        onRunAuthCheck={() => void handleRunAuthCheck()}
        onOpenSyncModal={() => {
          const target = activeProject ?? projects[0] ?? null;
          if (target) setSyncTarget(target);
          else notify('info', 'Select a project first to sync AGENTS.md.');
        }}
        onSignOut={
          authRequired
            ? () => {
                void logoutSession().then(() => {
                  setDrawerOpen(false);
                  setAuthRequired(true);
                  setAuthenticated(false);
                  notify('info', 'Signed out of NEXUS session.');
                });
              }
            : undefined
        }
      />

      {/* Opt-in Sync AGENTS.md Modal */}
      <SyncAgentsModal
        project={syncTarget}
        onClose={() => setSyncTarget(null)}
        onSync={(id, dryRun) => api.syncProjectContext(id, dryRun)}
      />

      <AuthDialog
        open={authDialogOpen}
        onAuthenticated={() => {
          setAuthenticated(true);
          setAuthEpoch((n) => n + 1);
          notify('info', 'Signed in to local NEXUS API.');
        }}
      />
    </div>
  );
}
