import { Suspense, lazy, useEffect, useMemo, useState } from 'react';
import { Box, Camera, Orbit, Square } from 'lucide-react';
import { InspectorDrawer, type InspectorSelection } from '../InspectorDrawer';
import { TaskGraphView } from '../TaskGraphView';
import { PROVIDER_HEX } from '../../providers';
import type { FailoverOverview, ProviderId, ProviderStatus, TaskRecord } from '../../types';
import { deriveMatrix } from './matrixModel';
import { WebGLBoundary, prefersReducedMotion, webglAvailable } from './webgl';

const CommandMatrix3D = lazy(() => import('./CommandMatrix3D'));

export type ViewportMode = '3d' | '2d';

interface Props {
  mode: ViewportMode;
  onMode: (m: ViewportMode) => void;
  providers: ProviderStatus[];
  tasks: TaskRecord[];
  order: ProviderId[];
  failover: FailoverOverview | null;
  projectId: string | null;
  projectLabel: string;
  hubLabel: string;
  dispatchReady: boolean;
  dispatchReason: string;
  fitSignal: number;
  onReassign: (taskId: string, provider: ProviderId) => void;
  onCancel: (taskId: string) => void;
  selectedTask: TaskRecord | null;
  onSelectTask: (t: TaskRecord | null) => void;
}

function Skeleton({ text }: { text: string }) {
  return (
    <div role="status" className="flex h-full items-center justify-center font-mono text-[11px] tracking-[0.2em] text-zinc-600">
      <span className="animate-breathe">{text}</span>
    </div>
  );
}

/**
 * The centrepiece: a real-time 3D orchestration viewport with a graceful 2D tactical fallback.
 * 3D is only mounted when WebGL actually works; render errors and context loss drop back to 2D.
 */
export function ViewportShell(props: Props) {
  const { mode, onMode, providers, tasks, order, failover, projectId } = props;
  const [gl, setGl] = useState<boolean>(() => webglAvailable());
  const [failure, setFailure] = useState<string | null>(null);
  const [autoOrbit, setAutoOrbit] = useState(false);
  const [resetSignal, setResetSignal] = useState(0);
  const [selection, setSelection] = useState<InspectorSelection>(null);
  const reduced = useMemo(() => prefersReducedMotion(), []);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 5000);
    return () => window.clearInterval(id);
  }, []);

  const model = useMemo(
    () => deriveMatrix({ providers, tasks, order, handoffs: failover?.handoffs ?? [], now, projectId }),
    [providers, tasks, order, failover, now, projectId]
  );
  const show3d = mode === '3d' && gl && !failure;
  const reason = mode === '3d' && !show3d ? failure ?? 'WebGL is not available on this device' : null;

  const fail = (why: string) => {
    setFailure(why);
    setGl(false);
  };

  return (
    <div className="relative h-full min-h-[320px] overflow-hidden border border-surface-border bg-surface-0" data-testid="viewport">
      {show3d ? (
        <WebGLBoundary onError={fail}>
          <Suspense fallback={<Skeleton text="INITIALISING 3D MATRIX…" />}>
            <CommandMatrix3D
              model={model}
              hubLabel={props.hubLabel}
              animate={!reduced}
              autoOrbit={autoOrbit}
              resetSignal={resetSignal}
              selectedProvider={selection?.kind === 'provider' ? selection.provider : null}
              onSelectProvider={(id) => setSelection({ kind: 'provider', provider: id })}
              onContextLost={() => fail('WebGL context lost')}
            />
          </Suspense>
          <InspectorDrawer
            selection={selection}
            tasks={tasks}
            providers={providers}
            handoffs={failover?.handoffs ?? []}
            checkpoints={(failover?.checkpoints ?? []) as Array<Record<string, unknown>>}
            dispatchReady={props.dispatchReady}
            dispatchReason={props.dispatchReason}
            onClose={() => setSelection(null)}
            onReassign={props.onReassign}
            onCancel={props.onCancel}
          />
        </WebGLBoundary>
      ) : (
        <TaskGraphView
          tasks={tasks}
          providers={providers}
          handoffs={failover?.handoffs ?? []}
          checkpoints={(failover?.checkpoints ?? []) as Array<Record<string, unknown>>}
          dispatchReady={props.dispatchReady}
          dispatchReason={props.dispatchReason}
          selectedId={props.selectedTask?.id ?? null}
          onSelect={props.onSelectTask}
          onReassign={props.onReassign}
          onCancel={props.onCancel}
          fitSignal={props.fitSignal}
          className="h-full"
        />
      )}

      <div className="pointer-events-none absolute left-3 top-3 font-mono text-[10px] tracking-[0.18em] text-zinc-500">
        {show3d ? 'ORCHESTRATION VIEWPORT · 3D' : 'TACTICAL VIEW · 2D'} · <span className="text-zinc-300">{props.projectLabel}</span>
      </div>

      {reason && (
        <div role="status" data-testid="viewport-fallback" className="absolute left-3 top-8 max-w-sm border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 font-mono text-[10px] text-amber-300">
          3D unavailable ({reason}); showing the 2D tactical view.
        </div>
      )}

      <div className="absolute bottom-3 left-3 flex items-center gap-1.5 font-mono text-[10px]">
        {show3d && (
          <>
            <button type="button" onClick={() => setResetSignal((n) => n + 1)} className="flex items-center gap-1 border border-surface-border bg-surface-1/90 px-2 py-1 text-zinc-300 hover:text-white">
              <Camera className="h-3 w-3" /> Reset Camera
            </button>
            <button
              type="button"
              aria-pressed={autoOrbit}
              onClick={() => setAutoOrbit((v) => !v)}
              className={`flex items-center gap-1 border px-2 py-1 ${autoOrbit ? 'border-zinc-400 bg-surface-2 text-white' : 'border-surface-border bg-surface-1/90 text-zinc-300 hover:text-white'}`}
            >
              <Orbit className="h-3 w-3" /> Auto-Orbit
            </button>
          </>
        )}
        <button
          type="button"
          onClick={() => {
            if (mode === '2d') {
              setFailure(null);
              setGl(webglAvailable());
            }
            onMode(mode === '3d' ? '2d' : '3d');
          }}
          className="flex items-center gap-1 border border-surface-border bg-surface-1/90 px-2 py-1 text-zinc-300 hover:text-white"
        >
          {mode === '3d' ? <Square className="h-3 w-3" /> : <Box className="h-3 w-3" />} {mode === '3d' ? '2D' : '3D'}
        </button>
      </div>

      {show3d && (
        <ul className="pointer-events-none absolute bottom-3 right-3 space-y-0.5 text-right font-mono text-[9px] text-zinc-500">
          {model.cores.map((c) => (
            <li key={c.id}>
              <span style={{ color: PROVIDER_HEX[c.id] }}>■</span> {c.id.toUpperCase()} {c.state}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
