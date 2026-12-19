import { Handle, Position, type NodeProps } from '@xyflow/react';
import { Cpu, GitBranch, Radar } from 'lucide-react';
import { providerHex } from '../../providers';
import type { ProviderStatus, TaskRecord } from '../../types';

export interface CoordinatorData extends Record<string, unknown> {
  dispatchReady: boolean;
  reason: string;
  active: boolean;
}
export interface LaneData extends Record<string, unknown> {
  provider: string;
  status: ProviderStatus | null;
  runningCount: number;
  taskCount: number;
}
export interface TaskNodeData extends Record<string, unknown> {
  task: TaskRecord;
  selected: boolean;
  handedOff: boolean;
}

const STATUS_TEXT: Record<string, string> = {
  done: 'text-codex',
  running: 'text-antigravity',
  leased: 'text-antigravity',
  blocked: 'text-red-400',
  cancelled: 'text-zinc-500',
  review: 'text-amber-300',
  planned: 'text-zinc-400',
  ready: 'text-sky-300',
};

const handleStyle = { width: 6, height: 6, background: '#3f3f46', border: '1px solid rgba(255,255,255,0.15)' };

export function CoordinatorNode({ data }: NodeProps) {
  const d = data as CoordinatorData;
  return (
    <div
      data-testid="node-coordinator"
      className="hud-glass w-[190px] rounded-sm px-3 py-2.5 font-mono"
      style={d.active ? { borderColor: 'rgba(255,255,255,0.28)' } : undefined}
    >
      <div className="flex items-center gap-2 text-[10px] uppercase tracking-widest text-zinc-400">
        <Radar className="h-3.5 w-3.5" /> Coordinator
      </div>
      <div className="mt-1 text-sm font-semibold text-zinc-100">NEXUS Hub</div>
      <div className={`mt-1 text-[10px] ${d.dispatchReady ? 'text-codex' : 'text-amber-400'}`}>
        {d.dispatchReady ? 'DISPATCH READY' : `FAIL-CLOSED · ${d.reason}`}
      </div>
      <Handle type="source" position={Position.Right} style={handleStyle} />
    </div>
  );
}

export function LaneNode({ data }: NodeProps) {
  const d = data as LaneData;
  const color = providerHex(d.provider);
  const active = d.runningCount > 0;
  const state = d.status?.paused ? 'paused' : d.status?.state ?? 'unknown';
  return (
    <div
      data-testid={`node-lane-${d.provider}`}
      className="hud-glass relative w-[210px] rounded-sm px-3 py-2.5 font-mono"
      style={{
        borderColor: active ? `${color}99` : undefined,
        // Restrained glow only on the provider that is actually executing.
        boxShadow: active ? `0 0 18px -4px ${color}88` : undefined,
      }}
    >
      {active && (
        <span
          aria-hidden
          className="animate-breathe pointer-events-none absolute -inset-[3px] rounded-sm border"
          style={{ borderColor: color }}
        />
      )}
      <Handle type="target" position={Position.Left} style={handleStyle} />
      <div className="flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-[10px] uppercase tracking-widest" style={{ color }}>
          <Cpu className="h-3.5 w-3.5" /> {d.provider}
        </span>
        <span className="text-[10px] text-zinc-500">{state}</span>
      </div>
      <div className="mt-1.5 flex items-center justify-between text-[10px] text-zinc-400">
        <span>{d.taskCount} task{d.taskCount === 1 ? '' : 's'}</span>
        <span className={active ? 'text-zinc-100' : ''}>{d.runningCount} running</span>
      </div>
      <Handle type="source" position={Position.Right} style={handleStyle} />
    </div>
  );
}

export function TaskNode({ data }: NodeProps) {
  const d = data as TaskNodeData;
  const t = d.task;
  const color = providerHex(t.provider);
  const running = t.status === 'running' || t.status === 'leased';
  return (
    <div
      data-testid={`node-task-${t.id}`}
      className="relative w-[240px] rounded-sm border bg-surface-1 px-3 py-2 text-left"
      style={{
        borderColor: d.selected ? 'rgba(244,244,245,0.7)' : 'rgba(255,255,255,0.08)',
        borderLeft: `3px solid ${color}`,
        boxShadow: running ? `0 0 16px -5px ${color}99` : undefined,
      }}
    >
      {running && (
        <span
          aria-hidden
          className="animate-breathe pointer-events-none absolute -inset-[3px] rounded-sm border"
          style={{ borderColor: color }}
        />
      )}
      <Handle type="target" position={Position.Left} style={handleStyle} />
      <div className="flex items-center justify-between font-mono text-[10px] uppercase tracking-wider">
        <span style={{ color }}>{t.provider}</span>
        <span className={STATUS_TEXT[t.status] ?? 'text-zinc-400'}>{t.status}</span>
      </div>
      <div className="mt-1 truncate font-mono text-xs font-semibold text-zinc-100">{t.id}</div>
      <div className="mt-0.5 line-clamp-2 text-[10px] leading-snug text-zinc-400">{t.objective}</div>
      {d.handedOff && (
        <div className="mt-1 flex items-center gap-1 font-mono text-[9px] text-amber-300">
          <GitBranch className="h-3 w-3" /> handed off ×{t.failover_count}
        </div>
      )}
      <Handle type="source" position={Position.Right} style={handleStyle} />
    </div>
  );
}

export const NODE_TYPES = {
  coordinator: CoordinatorNode,
  lane: LaneNode,
  task: TaskNode,
};
