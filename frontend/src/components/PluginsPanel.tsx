import { useCallback, useEffect, useRef, useState } from 'react';
import { PROVIDER_DOT, isProviderId } from '../providers';
import {
  TOOL_REQUESTED_EVENT,
  approveAndRun,
  denyCall,
  formatArgs,
  parseArgsInput,
  pluginApi,
  type PluginCall,
  type PluginCatalog,
  type PluginTool,
} from '../plugins';

interface Props {
  onNotify: (kind: 'info' | 'error', text: string) => void;
}

const POLL_MS = 3000;

function OriginDots({ origins }: { origins: string[] }) {
  return (
    <span className="inline-flex items-center gap-1" aria-label={`configured in: ${origins.join(', ') || 'unknown'}`}>
      {origins.map((o) => (
        <span
          key={o}
          title={o}
          className={`h-2 w-2 rounded-full ${isProviderId(o) ? PROVIDER_DOT[o] : 'bg-zinc-500'}`}
        />
      ))}
    </span>
  );
}

function ApprovalCard({ call, busy, onApprove, onDeny }: { call: PluginCall; busy: boolean; onApprove: () => void; onDeny: () => void }) {
  return (
    <div className="rounded-lg border border-amber-500/40 bg-amber-500/5 p-3" data-testid={`approval-${call.id}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="font-mono text-[11.5px] text-zinc-100">{call.tool}</span>
        <span className="text-[10.5px] text-zinc-400">asked by {call.requested_by}</span>
      </div>
      <p className="mt-1 text-[11px] text-zinc-400">This tool will run on your computer with your permissions. Check the arguments first.</p>
      <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded bg-black/30 p-2 font-mono text-[10.5px] text-zinc-200">
        {formatArgs(call.args)}
      </pre>
      <div className="mt-2 flex gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={onApprove}
          className="rounded-md bg-emerald-600/80 px-2.5 py-1 text-[11.5px] font-medium text-white hover:bg-emerald-600 disabled:opacity-50"
        >
          {call.approval_status === 'approved' ? 'Run' : 'Approve and run'}
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={onDeny}
          className="rounded-md border border-nx-line2 px-2.5 py-1 text-[11.5px] text-zinc-300 hover:bg-white/5 disabled:opacity-50"
        >
          Deny
        </button>
      </div>
    </div>
  );
}

function CallRow({ call }: { call: PluginCall }) {
  const tone = call.state === 'done' ? 'text-emerald-400' : call.state === 'running' ? 'text-sky-400' : 'text-zinc-400';
  return (
    <details className="rounded-md border border-nx-line2 bg-nx-panel px-2.5 py-1.5" data-testid={`call-${call.id}`}>
      <summary className="flex cursor-pointer items-center justify-between gap-2 text-[11.5px]">
        <span className="font-mono text-zinc-200">{call.tool}</span>
        <span className={`font-mono text-[10.5px] ${tone}`}>{call.state.replace('_', ' ')}</span>
      </summary>
      <pre className="mt-2 max-h-24 overflow-auto whitespace-pre-wrap break-words font-mono text-[10.5px] text-zinc-400">{formatArgs(call.args)}</pre>
      {call.result && (
        <pre className="mt-2 max-h-56 overflow-auto whitespace-pre-wrap break-words rounded bg-black/30 p-2 font-mono text-[10.5px] text-zinc-200">
          {call.result.error ?? (call.result.text || '(no text output)')}
        </pre>
      )}
    </details>
  );
}

function RequestForm({ tool, onDone }: { tool: PluginTool; onDone: (message: string | null, error: string | null) => void }) {
  const [text, setText] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    const parsed = parseArgsInput(text);
    if (!parsed.ok) {
      setProblem(parsed.message);
      return;
    }
    setBusy(true);
    const res = await pluginApi.request(tool.id, parsed.args);
    setBusy(false);
    if (!res.ok) {
      setProblem(res.message);
      return;
    }
    setProblem(null);
    onDone(`Requested ${tool.id}. Approve it below to run it.`, null);
  };
  return (
    <div className="mt-2 space-y-1.5">
      <label className="block text-[10.5px] text-zinc-400" htmlFor={`args-${tool.id}`}>
        Arguments (JSON object)
      </label>
      <textarea
        id={`args-${tool.id}`}
        value={text}
        onChange={(e) => setText(e.target.value)}
        rows={3}
        spellCheck={false}
        className="w-full rounded border border-nx-line2 bg-black/30 p-2 font-mono text-[10.5px] text-zinc-200"
        placeholder='{"query": "..."}'
      />
      {problem && <p className="text-[10.5px] text-rose-400" role="alert">{problem}</p>}
      <button
        type="button"
        disabled={busy}
        onClick={() => void submit()}
        className="rounded-md border border-nx-line2 px-2 py-1 text-[11px] text-zinc-200 hover:bg-white/5 disabled:opacity-50"
      >
        Request approval
      </button>
    </div>
  );
}

export function PluginsPanel({ onNotify }: Props) {
  const [catalog, setCatalog] = useState<PluginCatalog | null>(null);
  const [calls, setCalls] = useState<PluginCall[]>([]);
  const [busyCall, setBusyCall] = useState<string | null>(null);
  const [working, setWorking] = useState<'rescan' | 'refresh' | null>(null);
  const [openForm, setOpenForm] = useState<string | null>(null);
  const alive = useRef(true);

  const loadCalls = useCallback(async () => {
    const res = await pluginApi.calls();
    if (alive.current && res.ok) setCalls(res.data.calls);
  }, []);

  useEffect(() => {
    alive.current = true;
    void (async () => {
      const res = await pluginApi.catalog();
      if (!alive.current) return;
      if (res.ok) setCatalog(res.data);
      else onNotify('error', res.message);
    })();
    void loadCalls();
    const timer = window.setInterval(() => void loadCalls(), POLL_MS);
    const onRequested = () => void loadCalls();
    window.addEventListener(TOOL_REQUESTED_EVENT, onRequested);
    return () => {
      alive.current = false;
      window.clearInterval(timer);
      window.removeEventListener(TOOL_REQUESTED_EVENT, onRequested);
    };
  }, [loadCalls, onNotify]);

  const rescan = async () => {
    setWorking('rescan');
    const res = await pluginApi.rescan();
    setWorking(null);
    if (res.ok) {
      setCatalog(res.data);
      onNotify('info', 'Re-read provider configs. No server was started.');
    } else onNotify('error', res.message);
  };

  const refresh = async () => {
    setWorking('refresh');
    const res = await pluginApi.refresh();
    setWorking(null);
    if (!res.ok) {
      onNotify('error', res.message);
      return;
    }
    setCatalog(res.data);
    const failed = Object.keys(res.data.errors ?? {});
    onNotify(failed.length ? 'error' : 'info', failed.length ? `Could not list tools for: ${failed.join(', ')}` : `Found ${res.data.tools.length} tools.`);
  };

  const act = async (call: PluginCall, mode: 'approve' | 'deny') => {
    setBusyCall(call.id);
    if (mode === 'approve') {
      const res = await approveAndRun(call);
      if (!res.ok) onNotify('error', res.message);
      else onNotify(res.data.state === 'done' ? 'info' : 'error', res.data.state === 'done' ? `${call.tool} finished.` : `${call.tool} failed.`);
    } else {
      const res = await denyCall(call);
      onNotify(res.ok ? 'info' : 'error', res.ok ? `Denied ${call.tool}.` : res.message);
    }
    setBusyCall(null);
    await loadCalls();
  };

  const pending = calls.filter((c) => c.state === 'pending_approval');
  const history = calls.filter((c) => !pending.includes(c)).slice().reverse();

  return (
    <div className="space-y-4" data-testid="plugins-panel">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={working !== null}
          onClick={() => void rescan()}
          title="Re-read the provider configs. Starts nothing."
          className="rounded-md border border-nx-line2 px-2.5 py-1 text-[11.5px] text-zinc-200 hover:bg-white/5 disabled:opacity-50"
        >
          Rescan configs
        </button>
        <button
          type="button"
          disabled={working !== null}
          onClick={() => void refresh()}
          title="Starts each runnable server for a moment to list its tools."
          className="rounded-md border border-nx-line2 px-2.5 py-1 text-[11.5px] text-zinc-200 hover:bg-white/5 disabled:opacity-50"
        >
          {working === 'refresh' ? 'Listing tools…' : 'Refresh tools (starts servers)'}
        </button>
      </div>

      <section aria-label="Waiting for approval" className="space-y-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-zinc-400">Waiting for your approval ({pending.length})</h3>
        {pending.length === 0 ? (
          <p className="text-[11.5px] text-zinc-500">Nothing is waiting. Tools never run without your approval.</p>
        ) : (
          pending.map((c) => (
            <ApprovalCard key={c.id} call={c} busy={busyCall === c.id} onApprove={() => void act(c, 'approve')} onDeny={() => void act(c, 'deny')} />
          ))
        )}
      </section>

      <section aria-label="Servers" className="space-y-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-zinc-400">Servers</h3>
        {catalog === null ? (
          <p className="text-[11.5px] text-zinc-500">Loading…</p>
        ) : catalog.servers.length === 0 ? (
          <p className="text-[11.5px] text-zinc-500">No MCP servers found in the Claude, Codex or Antigravity configs.</p>
        ) : (
          catalog.servers.map((s) => (
            <div
              key={s.name}
              data-testid={`server-${s.name}`}
              className={`rounded-md border border-nx-line2 px-2.5 py-1.5 ${s.runnable ? 'bg-nx-panel' : 'bg-black/20 opacity-60'}`}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-[11.5px] text-zinc-100">{s.name}</span>
                <OriginDots origins={s.origins} />
              </div>
              <div className="text-[10.5px] text-zinc-400">
                {s.transport}
                {s.command ? ` · ${s.command}` : ''}
              </div>
              {!s.runnable && <div className="mt-0.5 text-[10.5px] text-amber-400">Blocked: {s.blocked_reason || 'cannot be run by NEXUS'}</div>}
            </div>
          ))
        )}
      </section>

      <section aria-label="Tools" className="space-y-2">
        <h3 className="text-[11px] font-semibold uppercase tracking-wide text-zinc-400">Tools ({catalog?.tools.length ?? 0})</h3>
        {catalog && catalog.tools.length === 0 && catalog.servers.some((s) => s.runnable) && (
          <p className="text-[11.5px] text-zinc-500">Press “Refresh tools” to list what each server offers.</p>
        )}
        {catalog?.tools.map((t) => (
          <div key={t.id} className="rounded-md border border-nx-line2 bg-nx-panel px-2.5 py-1.5" data-testid={`tool-${t.id}`}>
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[11.5px] text-zinc-100">{t.id}</span>
              <OriginDots origins={t.origins} />
            </div>
            {t.description && <p className="mt-0.5 text-[11px] text-zinc-400">{t.description}</p>}
            <div className="mt-1 flex flex-wrap gap-1.5 text-[10px]">
              {t.read_only_hint && <span className="rounded bg-white/5 px-1.5 py-0.5 text-zinc-400">server says read-only (not verified)</span>}
              {t.auto_approved && <span className="rounded bg-amber-500/10 px-1.5 py-0.5 text-amber-400">pre-approved in plugins.json</span>}
              <button type="button" className="text-sky-400 hover:underline" onClick={() => setOpenForm(openForm === t.id ? null : t.id)}>
                {openForm === t.id ? 'Close' : 'Request a call…'}
              </button>
            </div>
            {openForm === t.id && (
              <RequestForm
                tool={t}
                onDone={(message, error) => {
                  if (message) onNotify('info', message);
                  if (error) onNotify('error', error);
                  setOpenForm(null);
                  void loadCalls();
                }}
              />
            )}
          </div>
        ))}
      </section>

      {history.length > 0 && (
        <section aria-label="Recent calls" className="space-y-2">
          <h3 className="text-[11px] font-semibold uppercase tracking-wide text-zinc-400">Recent calls</h3>
          {history.map((c) => (
            <CallRow key={c.id} call={c} />
          ))}
        </section>
      )}
    </div>
  );
}
