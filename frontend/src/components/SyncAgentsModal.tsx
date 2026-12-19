import { useState } from 'react';
import { CheckCircle2, FileCheck2, X } from 'lucide-react';
import type { ProjectManifest, SyncResult } from '../types';

interface Props {
  project: ProjectManifest | null;
  onClose: () => void;
  onSync: (projectId: string, dryRun: boolean) => Promise<SyncResult>;
}

export function SyncAgentsModal({ project, onClose, onSync }: Props) {
  const [preview, setPreview] = useState<SyncResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!project) return null;

  const run = async (dryRun: boolean) => {
    setBusy(true);
    setError(null);
    try {
      setPreview(await onSync(project.project_id, dryRun));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-[2px]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Sync AGENTS.md"
        className="w-full max-w-lg rounded-xl border border-[#262932] bg-[#14161B] shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-[#22252E] px-5 py-3.5">
          <div className="flex items-center gap-2 text-sm font-medium text-zinc-100">
            <FileCheck2 className="h-4 w-4 text-sky-400" />
            Sync Shared Context
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close modal"
            className="rounded-md p-1 text-zinc-400 transition-colors hover:bg-white/5 hover:text-zinc-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-3 px-5 py-4 text-[13px] text-zinc-300">
          <p className="leading-relaxed text-zinc-400">
            Opt-in sync for <span className="font-medium text-zinc-100">{project.name}</span>. Preview writes no files; apply updates shared <code className="rounded bg-white/[0.06] px-1 py-0.5 font-mono text-[11px]">AGENTS.md</code> / <code className="rounded bg-white/[0.06] px-1 py-0.5 font-mono text-[11px]">CLAUDE.md</code> context safely.
          </p>
          <div className="truncate rounded-md border border-[#232630] bg-[#0F1115] px-3 py-2 font-mono text-[11px] text-zinc-400">
            {project.root_path}
          </div>

          {error && (
            <div className="rounded-md border border-red-500/30 bg-red-500/10 px-3 py-2 text-xs text-red-300">{error}</div>
          )}

          {preview && (
            <div className="space-y-1.5 rounded-lg border border-[#232630] bg-[#0F1115] p-3">
              <div className="flex items-center justify-between text-[11px] font-medium text-zinc-300">
                <span>{preview.dry_run ? 'Dry-run preview' : 'Applied'}</span>
                <span className="font-mono text-zinc-500">{preview.changed.length} changed</span>
              </div>
              <ul className="space-y-1 font-mono text-[11px]">
                {preview.files.map((f) => (
                  <li key={f.file} className="flex items-center justify-between gap-2 text-zinc-400">
                    <span className="truncate">{f.file}</span>
                    <span className="shrink-0 rounded bg-white/[0.06] px-1.5 py-0.5 text-[10px] text-zinc-300">
                      {f.action}
                    </span>
                  </li>
                ))}
              </ul>
              {!preview.dry_run && (
                <div className="mt-2 flex items-center gap-1.5 text-xs text-emerald-400">
                  <CheckCircle2 className="h-3.5 w-3.5" /> Context files synchronized.
                </div>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-[#22252E] px-5 py-3">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-3 py-1.5 text-xs font-medium text-zinc-400 transition-colors hover:bg-white/5 hover:text-zinc-100"
          >
            Close
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void run(true)}
            className="rounded-lg border border-[#2E323E] bg-[#1C1F27] px-3 py-1.5 text-xs font-medium text-zinc-100 transition-colors hover:bg-[#242833] disabled:opacity-50"
          >
            {busy ? 'Running…' : 'Preview Diff'}
          </button>
          <button
            type="button"
            disabled={busy || !preview?.dry_run}
            onClick={() => void run(false)}
            className="rounded-lg bg-zinc-100 px-3 py-1.5 text-xs font-medium text-zinc-950 transition-colors hover:bg-white disabled:opacity-40"
          >
            Apply Sync
          </button>
        </div>
      </div>
    </div>
  );
}
