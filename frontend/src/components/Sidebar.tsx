import { useMemo, useState } from 'react';
import {
  FileCheck2,
  FolderGit2,
  Layers,
  MessageSquare,
  PanelLeftClose,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import { PROVIDER_DISPLAY } from '../models';
import { PROVIDER_IDS, isEligible } from '../providers';
import type { ProjectManifest, ProviderId, ProviderStatus } from '../types';
import type { ThreadRecord } from '../v2Types';

export const ALL_PROJECTS = 'all-projects';

interface Props {
  collapsed: boolean;
  onCollapse: () => void;
  projects: ProjectManifest[];
  totalProjects: number;
  activeProjectId: string;
  onSelectProject: (id: string) => void;
  onRescan: () => void;
  rescanning: boolean;
  onOpenSyncModal: (project: ProjectManifest) => void;
  threads: ThreadRecord[];
  activeThreadId: string | null;
  onNewThread: () => void;
  onSelectThread: (id: string) => void;
  onDeleteThread: (id: string) => void;
  providers: ProviderStatus[];
  onOpenStatusDrawer: () => void;
}

function dotColor(p: ProviderStatus | undefined): string {
  if (!p) return 'bg-zinc-600';
  if (p.paused) return 'bg-amber-400';
  if (p.state === 'available' || (p.authentication === 'signed_in' && isEligible(p))) return 'bg-emerald-400';
  if (['quota_exhausted', 'auth_required', 'permission_blocked', 'offline'].includes(p.state)) return 'bg-red-400';
  if (p.state === 'rate_limited' || p.state === 'recovering') return 'bg-amber-400';
  return 'bg-zinc-500';
}

function shortTime(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  if (!Number.isFinite(diff) || diff < 60_000) return 'now';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)}m`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)}h`;
  return `${Math.floor(diff / 86_400_000)}d`;
}

export function Sidebar({
  collapsed,
  onCollapse,
  projects,
  totalProjects,
  activeProjectId,
  onSelectProject,
  onRescan,
  rescanning,
  onOpenSyncModal,
  threads,
  activeThreadId,
  onNewThread,
  onSelectThread,
  onDeleteThread,
  providers,
  onOpenStatusDrawer,
}: Props) {
  const [projQuery, setProjQuery] = useState('');
  const [showAllProjects, setShowAllProjects] = useState(false);

  const filteredProjects = useMemo(() => {
    const q = projQuery.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter((p) =>
      [p.name, p.project_id, p.origin_source, p.git_branch ?? '', ...p.detected_stack].join(' ').toLowerCase().includes(q)
    );
  }, [projects, projQuery]);

  const displayedProjects = projQuery.trim() || showAllProjects ? filteredProjects : filteredProjects.slice(0, 7);

  const groupedThreads = useMemo(() => {
    const map = new Map<string, ThreadRecord[]>();
    const sorted = [...threads].sort((a, b) => (b.updatedAt || '').localeCompare(a.updatedAt || ''));
    for (const t of sorted) {
      const key = t.projectId || ALL_PROJECTS;
      const list = map.get(key) ?? [];
      list.push(t);
      map.set(key, list);
    }
    return Array.from(map.entries());
  }, [threads]);

  const providerMap = useMemo(() => new Map<ProviderId, ProviderStatus>(providers.map((p) => [p.id, p])), [providers]);

  const activeManifest = projects.find((p) => p.project_id === activeProjectId) ?? null;

  if (collapsed) return null;

  return (
    <aside
      aria-label="NEXUS sidebar"
      className="flex h-full w-[260px] shrink-0 flex-col border-r border-[#20232C] bg-[#121418] select-none"
    >
      {/* Brand + Collapse */}
      <div className="flex h-11 shrink-0 items-center justify-between px-3">
        <div className="flex items-center gap-2">
          <span className="flex h-5 w-5 items-center justify-center rounded-md bg-[#1C2029] ring-1 ring-white/10">
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
          </span>
          <span className="text-[13px] font-semibold tracking-wide text-zinc-100">NEXUS</span>
        </div>
        <button
          type="button"
          onClick={onCollapse}
          title="Collapse sidebar (Ctrl+B)"
          aria-label="Collapse sidebar"
          className="rounded-md p-1.5 text-zinc-400 transition-colors hover:bg-white/5 hover:text-zinc-100"
        >
          <PanelLeftClose className="h-4 w-4" />
        </button>
      </div>

      {/* Primary Action */}
      <div className="px-2.5 pb-2.5">
        <button
          type="button"
          onClick={onNewThread}
          className="flex w-full items-center gap-2 rounded-lg border border-[#2A2E38] bg-[#191C22] px-3 py-2 text-[13px] font-medium text-zinc-100 transition-colors hover:border-[#3A3F4D] hover:bg-[#1F232B]"
        >
          <Plus className="h-4 w-4 text-zinc-300" />
          New Thread
        </button>
      </div>

      {/* Scrollable Middle */}
      <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-2.5 pb-3">
        {/* Projects Section */}
        <section aria-label="Projects">
          <div className="mb-1.5 flex items-center justify-between px-1">
            <span className="text-[11px] font-medium text-zinc-500">
              Projects <span className="font-mono text-[10px] text-zinc-600">{totalProjects}</span>
            </span>
            <div className="flex items-center gap-0.5">
              {activeManifest && (
                <button
                  type="button"
                  onClick={() => onOpenSyncModal(activeManifest)}
                  title={`Sync AGENTS.md for ${activeManifest.name}`}
                  aria-label="Sync AGENTS.md"
                  className="rounded p-1 text-zinc-500 transition-colors hover:bg-white/5 hover:text-zinc-200"
                >
                  <FileCheck2 className="h-3.5 w-3.5" />
                </button>
              )}
              <button
                type="button"
                onClick={onRescan}
                disabled={rescanning}
                title="Rescan workspace projects"
                aria-label="Rescan workspace projects"
                className="rounded p-1 text-zinc-500 transition-colors hover:bg-white/5 hover:text-zinc-200 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${rescanning ? 'animate-spin' : ''}`} />
              </button>
            </div>
          </div>

          <label className="mb-1.5 flex items-center gap-1.5 rounded-md border border-[#22252F] bg-[#0E1014] px-2 py-1 focus-within:border-[#3A3F4D]">
            <Search className="h-3.5 w-3.5 shrink-0 text-zinc-500" />
            <input
              aria-label="Search projects"
              value={projQuery}
              onChange={(e) => setProjQuery(e.target.value)}
              placeholder="Filter projects…"
              className="w-full bg-transparent text-[12px] text-zinc-200 placeholder:text-zinc-600 focus:outline-none"
            />
          </label>

          <ul className="space-y-0.5" aria-label="Project list">
            <li>
              <button
                type="button"
                onClick={() => onSelectProject(ALL_PROJECTS)}
                className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition-colors ${
                  activeProjectId === ALL_PROJECTS
                    ? 'bg-white/[0.08] font-medium text-zinc-100'
                    : 'text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200'
                }`}
              >
                <Layers className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                <span className="truncate">All Projects</span>
              </button>
            </li>
            {displayedProjects.map((p) => {
              const active = p.project_id === activeProjectId;
              return (
                <li key={p.project_id}>
                  <button
                    type="button"
                    onClick={() => onSelectProject(p.project_id)}
                    className={`group flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-[12.5px] transition-colors ${
                      active
                        ? 'bg-white/[0.08] font-medium text-zinc-100'
                        : 'text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200'
                    }`}
                  >
                    <FolderGit2 className="h-3.5 w-3.5 shrink-0 text-zinc-500 group-hover:text-zinc-400" />
                    <span className="min-w-0 flex-1 truncate">{p.name}</span>
                    {p.is_dirty === true && (
                      <span title="Uncommitted changes" className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-400/80" />
                    )}
                  </button>
                </li>
              );
            })}
            {!projQuery.trim() && filteredProjects.length > 7 && (
              <li>
                <button
                  type="button"
                  onClick={() => setShowAllProjects((v) => !v)}
                  className="w-full rounded-md px-2 py-1 text-left text-[11px] text-zinc-500 transition-colors hover:text-zinc-300"
                >
                  {showAllProjects ? 'Show fewer' : `Show all ${filteredProjects.length} projects`}
                </button>
              </li>
            )}
          </ul>
        </section>

        {/* Thread History Section */}
        <section aria-label="Threads" className="min-h-0 flex-1">
          <div className="mb-1.5 px-1 text-[11px] font-medium text-zinc-500">Threads</div>
          {groupedThreads.length === 0 ? (
            <div className="px-2 py-2 text-[12px] text-zinc-600">No threads yet. Start one below.</div>
          ) : (
            <div className="space-y-3">
              {groupedThreads.map(([projId, list]) => {
                const label =
                  projId === ALL_PROJECTS
                    ? 'All Projects'
                    : projects.find((p) => p.project_id === projId)?.name ?? projId;
                return (
                  <div key={projId}>
                    <div className="mb-1 truncate px-2 font-mono text-[10px] uppercase tracking-wider text-zinc-600">
                      {label}
                    </div>
                    <ul className="space-y-0.5">
                      {list.map((t) => {
                        const active = t.id === activeThreadId;
                        return (
                          <li key={t.id} className="group relative flex items-center">
                            <button
                              type="button"
                              onClick={() => onSelectThread(t.id)}
                              className={`flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1.5 pr-7 text-left text-[12.5px] transition-colors ${
                                active
                                  ? 'bg-white/[0.08] font-medium text-zinc-100'
                                  : 'text-zinc-400 hover:bg-white/[0.04] hover:text-zinc-200'
                              }`}
                            >
                              <MessageSquare className="h-3.5 w-3.5 shrink-0 text-zinc-500" />
                              <span className="min-w-0 flex-1 truncate">{t.title}</span>
                              <span className="shrink-0 font-mono text-[10px] text-zinc-600">{shortTime(t.updatedAt)}</span>
                            </button>
                            <button
                              type="button"
                              onClick={() => onDeleteThread(t.id)}
                              title="Delete thread"
                              aria-label={`Delete ${t.title}`}
                              className="absolute right-1 hidden rounded p-1 text-zinc-500 hover:bg-white/10 hover:text-zinc-200 group-hover:block"
                            >
                              <Trash2 className="h-3 w-3" />
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </div>

      {/* Quiet Bottom Health Pill */}
      <div className="shrink-0 border-t border-[#1D2028] p-2">
        <button
          type="button"
          onClick={onOpenStatusDrawer}
          aria-label="Open system and failover status"
          className="flex w-full items-center justify-between rounded-lg border border-transparent px-2.5 py-2 text-[11.5px] text-zinc-400 transition-colors hover:border-[#262932] hover:bg-white/[0.04] hover:text-zinc-100"
        >
          <span className="flex items-center gap-3">
            {PROVIDER_IDS.map((id) => (
              <span key={id} className="inline-flex items-center gap-1.5" title={`${PROVIDER_DISPLAY[id]}: ${providerMap.get(id)?.state ?? 'unknown'}`}>
                <span className={`h-2 w-2 rounded-full ${dotColor(providerMap.get(id))}`} />
                <span className="text-[11px]">{id === 'antigravity' ? 'AGY' : PROVIDER_DISPLAY[id]}</span>
              </span>
            ))}
          </span>
        </button>
      </div>
    </aside>
  );
}
