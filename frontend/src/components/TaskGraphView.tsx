import { useMemo } from 'react';
import {
  Background,
  Controls,
  MiniMap,
  Position,
  ReactFlow,
  type Edge,
  type Node,
} from '@xyflow/react';
import '@xyflow/react/dist/style.css';
import type { TaskRecord } from '../types';

interface Props {
  tasks: TaskRecord[];
  selectedId: string | null;
  onSelect: (task: TaskRecord) => void;
}

const STATUS_BORDER: Record<string, string> = {
  done: '#10a37f',
  running: '#4285f4',
  leased: '#4285f4',
  blocked: '#ef4444',
  cancelled: '#64748b',
  review: '#f59e0b',
  planned: '#334155',
  ready: '#38bdf8',
};

export function TaskGraphView({ tasks, selectedId, onSelect }: Props) {
  const { nodes, edges } = useMemo(() => {
    const depth = new Map<string, number>();
    const byId = new Map(tasks.map((t) => [t.id, t]));

    const computeDepth = (id: string, seen = new Set<string>()): number => {
      if (depth.has(id)) return depth.get(id)!;
      if (seen.has(id)) return 0;
      seen.add(id);
      const t = byId.get(id);
      if (!t || t.dependencies.length === 0) {
        depth.set(id, 0);
        return 0;
      }
      const d = 1 + Math.max(...t.dependencies.map((dep) => computeDepth(dep, seen)));
      depth.set(id, d);
      return d;
    };

    const rowCounter = new Map<number, number>();
    const builtNodes: Node[] = tasks.map((t) => {
      const col = computeDepth(t.id);
      const row = rowCounter.get(col) ?? 0;
      rowCounter.set(col, row + 1);
      const accent = t.provider === 'codex' ? '#10a37f' : '#4285f4';
      const border = selectedId === t.id ? '#e4e4e7' : STATUS_BORDER[t.status] ?? '#334155';
      return {
        id: t.id,
        position: { x: col * 290 + 30, y: row * 125 + 30 },
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        width: 240,
        height: 84,
        data: {
          label: (
            <div className="text-left leading-tight">
              <div className="flex items-center justify-between gap-2 text-[10px] uppercase tracking-wider">
                <span style={{ color: accent }}>{t.provider}</span>
                <span className="text-zinc-400">{t.status}</span>
              </div>
              <div className="mt-1 truncate text-xs font-semibold text-zinc-100">{t.id}</div>
              <div className="mt-1 line-clamp-2 text-[10px] font-normal text-zinc-400">{t.objective}</div>
            </div>
          ),
        },
        style: {
          background: '#171b22',
          borderTop: `1.5px solid ${border}`,
          borderRight: `1.5px solid ${border}`,
          borderBottom: `1.5px solid ${border}`,
          borderLeft: `4px solid ${accent}`,
          borderRadius: 4,
          width: 240,
          padding: 10,
          color: '#e4e4e7',
        },
      };
    });

    const builtEdges: Edge[] = [];
    for (const t of tasks) {
      for (const dep of t.dependencies) {
        if (!byId.has(dep)) continue;
        const blocked = t.status === 'blocked' || byId.get(dep)?.status === 'blocked';
        builtEdges.push({
          id: `${dep}->${t.id}`,
          source: dep,
          target: t.id,
          animated: t.status === 'running' || t.status === 'leased',
          style: { stroke: blocked ? '#ef4444' : '#475569', strokeWidth: 1.5 },
        });
      }
    }
    return { nodes: builtNodes, edges: builtEdges };
  }, [tasks, selectedId]);

  if (tasks.length === 0) {
    return (
      <div className="flex h-80 items-center justify-center border border-surface-border bg-surface-1 font-mono text-xs text-zinc-400">
        No tasks in coordinator ledger yet. Submit a master prompt in Mission Control to generate a DAG.
      </div>
    );
  }

  return (
    <div className="h-[460px] w-full border border-surface-border bg-surface-0">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        fitView
        onNodeClick={(_, node) => {
          const hit = tasks.find((t) => t.id === node.id);
          if (hit) onSelect(hit);
        }}
      >
        <Background color="#1e2430" gap={20} size={1} />
        <Controls />
        <MiniMap
          nodeStrokeColor="#475569"
          nodeColor={(n) => {
            const t = tasks.find((item) => item.id === n.id);
            if (!t) return '#334155';
            return t.provider === 'codex' ? '#10a37f' : '#4285f4';
          }}
          maskColor="rgba(11,13,16,0.75)"
        />
      </ReactFlow>
    </div>
  );
}
