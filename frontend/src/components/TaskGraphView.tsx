import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Background,
  BackgroundVariant,
  MarkerType,
  MiniMap,
  Panel,
  ReactFlow,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import '@xyflow/react/dist/xy-theme.css';
import { Maximize2, Network } from 'lucide-react';
import { InspectorDrawer, type InspectorSelection } from './InspectorDrawer';
import { COORDINATOR_ID, laneId, layoutGraph, type XY } from './graph/layout';
import { NODE_TYPES } from './graph/nodes';
import { COORDINATOR_HEX, PROVIDER_IDS, providerHex } from '../providers';
import type { HandoffRecord, ProviderId, ProviderStatus, TaskRecord } from '../types';

interface Props {
  tasks: TaskRecord[];
  providers: ProviderStatus[];
  handoffs: HandoffRecord[];
  checkpoints: Array<Record<string, unknown>>;
  dispatchReady: boolean;
  dispatchReason: string;
  selectedId: string | null;
  onSelect: (task: TaskRecord | null) => void;
  onReassign: (taskId: string, provider: ProviderId) => void;
  onCancel: (taskId: string) => void;
  /** Increment to request a fit-view (used by the command palette). */
  fitSignal?: number;
  className?: string;
}

const isRunning = (t: TaskRecord) => t.status === 'running' || t.status === 'leased';
const DIM = '#2a303b';

function FitOnSignal({ signal }: { signal: number }) {
  const { fitView } = useReactFlow();
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    void fitView({ duration: 250, padding: 0.15 });
  }, [signal, fitView]);
  return null;
}

function MiniControls({ onAutoLayout }: { onAutoLayout: () => void }) {
  const { fitView } = useReactFlow();
  const btn =
    'inline-flex items-center gap-1 rounded-sm border border-surface-border bg-surface-1/90 px-2 py-1 font-mono text-[10px] uppercase tracking-wider text-zinc-300 hover:bg-surface-2 hover:text-white';
  return (
    <Panel position="top-left" className="flex gap-1.5">
      <button type="button" className={btn} onClick={() => void fitView({ duration: 250, padding: 0.15 })}>
        <Maximize2 className="h-3 w-3" /> Fit View
      </button>
      <button type="button" className={btn} onClick={onAutoLayout}>
        <Network className="h-3 w-3" /> Auto-Layout
      </button>
    </Panel>
  );
}

export function TaskGraphView(props: Props) {
  const { tasks, providers, handoffs, selectedId, onSelect } = props;
  const moved = useRef<Record<string, XY>>({});
  const [selection, setSelection] = useState<InspectorSelection>(null);

  const layout = useMemo(() => layoutGraph(tasks), [tasks]);

  const latestHandoff = useMemo(() => {
    const m = new Map<string, HandoffRecord>();
    for (const h of handoffs) if (!m.has(h.task_id)) m.set(h.task_id, h);
    return m;
  }, [handoffs]);

  const buildNodes = useCallback((): Node[] => {
    const at = (id: string): XY => moved.current[id] ?? layout[id] ?? { x: 0, y: 0 };
    const nodes: Node[] = [
      {
        id: COORDINATOR_ID,
        type: 'coordinator',
        position: at(COORDINATOR_ID),
        data: { dispatchReady: props.dispatchReady, reason: props.dispatchReason, active: tasks.some(isRunning) },
      },
    ];
    for (const pid of PROVIDER_IDS) {
      const mine = tasks.filter((t) => t.provider === pid);
      nodes.push({
        id: laneId(pid),
        type: 'lane',
        position: at(laneId(pid)),
        data: {
          provider: pid,
          status: providers.find((p) => p.id === pid) ?? null,
          runningCount: mine.filter(isRunning).length,
          taskCount: mine.length,
        },
      });
    }
    for (const t of tasks) {
      nodes.push({
        id: t.id,
        type: 'task',
        position: at(t.id),
        data: { task: t, selected: selectedId === t.id, handedOff: t.failover_count > 0 },
      });
    }
    return nodes;
  }, [tasks, providers, layout, selectedId, props.dispatchReady, props.dispatchReason]);

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>(buildNodes());
  useEffect(() => setNodes(buildNodes()), [buildNodes, setNodes]);

  const edges = useMemo<Edge[]>(() => {
    const out: Edge[] = [];
    const byId = new Map(tasks.map((t) => [t.id, t]));
    for (const pid of PROVIDER_IDS) {
      const active = tasks.some((t) => t.provider === pid && isRunning(t));
      out.push({
        id: `hub->${pid}`,
        source: COORDINATOR_ID,
        target: laneId(pid),
        animated: active,
        style: { stroke: active ? providerHex(pid) : DIM, strokeWidth: active ? 1.8 : 1.2, strokeDasharray: active ? undefined : '3 5' },
      });
    }
    for (const t of tasks) {
      const running = isRunning(t);
      out.push({
        id: `lane->${t.id}`,
        source: laneId(t.provider),
        target: t.id,
        animated: running,
        style: { stroke: running ? providerHex(t.provider) : DIM, strokeWidth: running ? 1.6 : 1 },
      });
      for (const dep of t.dependencies) {
        if (!byId.has(dep)) continue;
        const blocked = t.status === 'blocked' || byId.get(dep)?.status === 'blocked';
        out.push({
          id: `dep:${dep}->${t.id}`,
          source: dep,
          target: t.id,
          markerEnd: { type: MarkerType.ArrowClosed, color: blocked ? '#ef4444' : '#52525b', width: 14, height: 14 },
          style: { stroke: blocked ? '#ef4444' : '#52525b', strokeWidth: 1.3 },
        });
      }
      const h = latestHandoff.get(t.id);
      if (h && h.previous_provider !== t.provider) {
        // Handoff edge: coloured by the provider the task jumped FROM.
        out.push({
          id: `handoff:${h.id}`,
          source: laneId(h.previous_provider),
          target: t.id,
          animated: running,
          label: `handoff ${h.previous_provider} → ${t.provider}`,
          labelStyle: { fill: providerHex(h.previous_provider), fontSize: 9, fontFamily: 'ui-monospace, monospace' },
          labelBgStyle: { fill: '#0D1119', fillOpacity: 0.9 },
          style: { stroke: providerHex(h.previous_provider), strokeWidth: 1.6, strokeDasharray: '7 4' },
        });
      }
    }
    return out;
  }, [tasks, latestHandoff]);

  const handleAutoLayout = useCallback(() => {
    moved.current = {};
    setNodes(buildNodes());
  }, [buildNodes, setNodes]);

  const [autoFit, setAutoFit] = useState(0);
  const fitSignal = (props.fitSignal ?? 0) + autoFit;

  const close = () => {
    setSelection(null);
    onSelect(null);
  };

  // Keep the drawer's task fresh as the ledger updates.
  const liveSelection: InspectorSelection =
    selection?.kind === 'task' ? { kind: 'task', task: tasks.find((t) => t.id === selection.task.id) ?? selection.task } : selection;

  return (
    <div className={`relative overflow-hidden border border-surface-border bg-surface-0 ${props.className ?? 'h-[560px]'}`}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={NODE_TYPES}
        onNodesChange={onNodesChange}
        fitView
        fitViewOptions={{ padding: 0.15 }}
        minZoom={0.2}
        maxZoom={1.6}
        forceColorMode="dark"
        proOptions={{ hideAttribution: true }}
        onNodeDragStop={(_, node) => {
          moved.current[node.id] = node.position;
        }}
        onPaneClick={close}
        onNodeClick={(_, node) => {
          if (node.id === COORDINATOR_ID) {
            setSelection({ kind: 'coordinator' });
            onSelect(null);
          } else if (node.id.startsWith('lane:')) {
            setSelection({ kind: 'provider', provider: node.id.slice(5) });
            onSelect(null);
          } else {
            const hit = tasks.find((t) => t.id === node.id);
            if (hit) {
              setSelection({ kind: 'task', task: hit });
              onSelect(hit);
            }
          }
        }}
      >
        <Background variant={BackgroundVariant.Dots} color="#232a36" gap={22} size={1.2} />
        <MiniControls
          onAutoLayout={() => {
            handleAutoLayout();
            setAutoFit((n) => n + 1);
          }}
        />
        <FitOnSignal signal={fitSignal} />
        <MiniMap
          pannable
          zoomable
          nodeStrokeColor="#3f3f46"
          nodeColor={(n) => {
            if (n.id === COORDINATOR_ID) return COORDINATOR_HEX;
            if (n.id.startsWith('lane:')) return providerHex(n.id.slice(5));
            const t = tasks.find((item) => item.id === n.id);
            return t ? providerHex(t.provider) : '#334155';
          }}
          maskColor="rgba(7,9,13,0.78)"
          style={{ background: '#0D1119', border: '1px solid rgba(255,255,255,0.08)' }}
        />
        {tasks.length === 0 && (
          <Panel position="bottom-center" className="mb-6 rounded-sm border border-surface-border bg-surface-1/90 px-3 py-2 font-mono text-[11px] text-zinc-400">
            No tasks in the coordinator ledger yet. Press <kbd className="rounded-sm border border-surface-border px-1">Ctrl</kbd>+<kbd className="rounded-sm border border-surface-border px-1">K</kbd> → Dispatch New Task.
          </Panel>
        )}
      </ReactFlow>
      <InspectorDrawer
        selection={liveSelection}
        tasks={tasks}
        providers={providers}
        handoffs={handoffs}
        checkpoints={props.checkpoints}
        dispatchReady={props.dispatchReady}
        dispatchReason={props.dispatchReason}
        onClose={close}
        onReassign={props.onReassign}
        onCancel={props.onCancel}
      />
    </div>
  );
}
