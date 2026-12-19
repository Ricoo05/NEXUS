import { useMemo, useState } from 'react';
import { FileCheck2, FolderGit2, Layers, RefreshCw, Search } from 'lucide-react';
import { providerHex } from '../providers';
import type { Origin, ProjectManifest, SyncResult, WorkspaceRoot } from '../types';

export const ALL_PROJECTS = 'all-projects';

const ORIGIN_STYLE: Record<Origin | 'nexus', { label: string; cls: string }> = {
  codex: { label: 'CODEX', cls: 'border-codex/40 bg-codex/10 text-codex' },
  antigravity: { label: 'ANTIGRAVITY', cls: 'border-antigravity/40 bg-antigravity/10 text-antigravity' },
  claude: { label: 'CLAUDE', cls: 'border-claude/40 bg-claude/10 text-claude' },
  local: { label: 'LOCAL', cls: 'border-surface-border bg-surface-2 text-zinc-400' },
  nexus: { label: 'NEXUS', cls: 'border-zinc-400/50 bg-zinc-400/10 text-zinc-200' },
};

export function originBadge(p: Pick<ProjectManifest, 'origin_source' | 'is_self'>) {
  return p.is_self ? ORIGIN_STYLE.nexus : ORIGIN_STYLE[p.origin_source] ?? ORIGIN_STYLE.local;
}

interface Props {
  projects: ProjectManifest[];
  total: number;
  roots: WorkspaceRoot[];
  active: string;
  onActive: (id: string) => void;
  onRescan: () => void;
  rescanning: boolean;
  lastScannedAt: string | null;
  /** Preview (dry-run) or apply the opt-in AGENTS.md / CLAUDE.md sync. */
  onSync: (id: string, dryRun: boolean) => Promise<SyncResult>;
}

const RENDER_CAP = 150;

function DirtyDot({ dirty }: { dirty: boolean | null }) {
  const cls = dirty === null ? 'bg-zinc-600' : dirty ? 'bg-amber-400' : 'bg-codex';
  const label = dirty === null ? 'git state unknown' : dirty ? 'uncommitted changes' : 'clean';
  return <span title={label} aria-label={label} className={`inline-block h-1.5 w-1.5 shrink-0 rounded-full ${cls}`} />;
}

export function ProjectExplorer({ projects, total, roots, active, onActive, onRescan, rescanning, lastScannedAt, onSync }: Props) {
  const [query, setQuery] = useState('');
  const [preview, setPreview] = useState<{ id: string; result: SyncResult } | null>(null);
  const [syncError, setSyncError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return projects;
    return projects.filter((p) =>
      [p.project_id, p.name, p.root_path, p.summary, p.git_branch ?? '', ...p.detected_stack, p.origin_source].join(' ').toLowerCase().includes(q)
    );
  }, [projects, query]);
  const visible = expanded ? filtered : filtered.slice(0, RENDER_CAP);

  const runPreview = async (id: string) => {
    setBusy(true);
    setSyncError(null);
    try {
      setPreview({ id, result: await onSync(id, true) });
    } catch (err) {
      setSyncError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  const apply = async () => {
    if (!preview) return;
    setBusy(true);
    try {
      const result = await onSync(preview.id, false);
      setPreview({ id: preview.id, result });
    } catch (err) {
      setSyncError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const activeProject = projects.find((p) => p.project_id === active);
  const missingRoots = roots.filter((r) => r.enabled && !r.exists);

  return (
    <section aria-label="Shared projects explorer" className="flex min-h-0 flex-1 flex-col">
      <div className="flex items-center justify-between px-3 pb-1.5 pt-3">
        <h2 className="font-mono text-[10px] font-semibold uppercase tracking-[0.18em] text-zinc-400">Shared Projects</h2>
        <button
          type="button"
          onClick={onRescan}
          disabled={rescanning}
          aria-label="Rescan workspace projects"
          className="flex items-center gap-1 border border-surface-border bg-surface-2 px-1.5 py-0.5 font-mono text-[10px] text-zinc-300 hover:text-white disabled:opacity-50"
        >
          <RefreshCw className={`h-3 w-3 ${rescanning ? 'animate-spin motion-reduce:animate-none' : ''}`} /> {rescanning ? 'SCANNING' : 'RESCAN'}
        </button>
      </div>
      <div className="px-3 pb-2">
        <label className="flex items-center gap-1.5 border border-surface-border bg-surface-0 px-2 py-1">
          <Search className="h-3 w-3 text-zinc-500" />
          <input
            aria-label="Search projects"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={`Search ${total} projects…`}
            className="w-full bg-transparent font-mono text-[11px] text-zinc-200 placeholder:text-zinc-600 focus:outline-none"
          />
        </label>
        <div className="mt-1 font-mono text-[9px] tabular-nums text-zinc-600">
          {total} indexed · {roots.filter((r) => r.enabled).length} roots · {lastScannedAt ? `scanned ${lastScannedAt.replace('T', ' ').replace('Z', '')}` : 'not scanned yet'}
        </div>
        {missingRoots.length > 0 && (
          <div className="mt-1 font-mono text-[9px] text-amber-300">root not found: {missingRoots.map((r) => r.path).join(', ')}</div>
        )}
      </div>

      <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2" aria-label="Projects">
        <li>
          <button
            type="button"
            onClick={() => onActive(ALL_PROJECTS)}
            aria-pressed={active === ALL_PROJECTS}
            className={`flex w-full items-center gap-2 border px-2 py-1.5 text-left font-mono text-[11px] ${
              active === ALL_PROJECTS ? 'border-zinc-500 bg-surface-2 text-white' : 'border-transparent text-zinc-400 hover:bg-surface-2/60'
            }`}
          >
            <Layers className="h-3.5 w-3.5" /> ALL PROJECTS <span className="ml-auto tabular-nums text-zinc-500">{total}</span>
          </button>
        </li>
        {total === 0 && (
          <li className="px-2 py-3 font-mono text-[10px] leading-relaxed text-zinc-500">
            No projects indexed yet. Press RESCAN to index your workspace roots.
          </li>
        )}
        {visible.map((p) => {
          const badge = originBadge(p);
          const on = active === p.project_id;
          return (
            <li key={p.project_id}>
              <button
                type="button"
                onClick={() => onActive(p.project_id)}
                aria-pressed={on}
                data-testid={`project-${p.project_id}`}
                className={`w-full border px-2 py-1.5 text-left ${on ? 'border-zinc-500 bg-surface-2' : 'border-transparent hover:bg-surface-2/60'}`}
              >
                <div className="flex items-center gap-1.5">
                  <FolderGit2 className="h-3 w-3 shrink-0 text-zinc-500" />
                  <span className="min-w-0 truncate font-mono text-[11px] font-medium text-zinc-100">{p.name}</span>
                  <span className={`ml-auto shrink-0 border px-1 font-mono text-[8px] tracking-wider ${badge.cls}`}>{badge.label}</span>
                </div>
                <div className="mt-0.5 flex items-center gap-1.5 pl-[18px] font-mono text-[10px] text-zinc-500">
                  <DirtyDot dirty={p.is_dirty} />
                  <span className="min-w-0 truncate">{p.git_branch ?? 'no git'}</span>
                  {p.worktrees.length > 1 && <span title="linked worktrees">⑂{p.worktrees.length - 1}</span>}
                  {p.last_active_provider && <span style={{ color: providerHex(p.last_active_provider) }}>● {p.last_active_provider}</span>}
                </div>
                {p.detected_stack.length > 0 && (
                  <div className="mt-1 flex flex-wrap gap-1 pl-[18px]">
                    {p.detected_stack.slice(0, 4).map((s) => (
                      <span key={s} className="border border-surface-border px-1 font-mono text-[9px] text-zinc-400">{s}</span>
                    ))}
                  </div>
                )}
              </button>
            </li>
          );
        })}
        {!expanded && filtered.length > RENDER_CAP && (
          <li>
            <button type="button" onClick={() => setExpanded(true)} className="w-full py-1 font-mono text-[10px] text-zinc-400 hover:text-white">
              show {filtered.length - RENDER_CAP} more
            </button>
          </li>
        )}
        {query && filtered.length === 0 && <li className="px-2 py-2 font-mono text-[10px] text-zinc-500">No matches.</li>}
      </ul>

      {activeProject && (
        <div className="border-t border-surface-border px-3 py-2">
          <div className="truncate font-mono text-[9px] text-zinc-500" title={activeProject.root_path}>{activeProject.root_path}</div>
          {!preview || preview.id !== activeProject.project_id ? (
            <button
              type="button"
              disabled={busy}
              onClick={() => void runPreview(activeProject.project_id)}
              className="mt-1.5 flex w-full items-center justify-center gap-1.5 border border-surface-border bg-surface-2 px-2 py-1 font-mono text-[10px] text-zinc-200 hover:text-white disabled:opacity-50"
            >
              <FileCheck2 className="h-3 w-3" /> Sync AGENTS.md / CLAUDE.md
            </button>
          ) : (
            <div data-testid="sync-preview" className="mt-1.5 space-y-1 font-mono text-[10px]">
              <div className="text-zinc-400">
                {preview.result.dry_run ? 'Preview — nothing written yet:' : preview.result.changed.length ? 'Synced:' : 'Nothing needed changing:'}
              </div>
              {preview.result.files.map((f) => (
                <div key={f.file} className="flex justify-between gap-2 text-zinc-300">
                  <span className="truncate">{f.file}</span>
                  <span className={f.action === 'skipped' ? 'text-amber-300' : f.action === 'unchanged' ? 'text-zinc-500' : 'text-codex'} title={f.reason}>
                    {f.action}{f.reason ? ` (${f.reason})` : ''}
                  </span>
                </div>
              ))}
              <div className="text-[9px] text-zinc-600">Existing text is never overwritten; AGENTS.md stays under 24 KB.</div>
              <div className="flex gap-1.5">
                {preview.result.dry_run && (
                  <button type="button" disabled={busy} onClick={() => void apply()} className="flex-1 border border-codex/50 bg-codex/10 px-2 py-1 text-codex hover:bg-codex/20 disabled:opacity-50">
                    APPLY
                  </button>
                )}
                <button type="button" onClick={() => setPreview(null)} className="flex-1 border border-surface-border bg-surface-2 px-2 py-1 text-zinc-300">
                  {preview.result.dry_run ? 'CANCEL' : 'DONE'}
                </button>
              </div>
            </div>
          )}
          {syncError && <div className="mt-1 font-mono text-[10px] text-red-300">{syncError}</div>}
        </div>
      )}
    </section>
  );
}
