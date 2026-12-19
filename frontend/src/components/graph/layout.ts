import type { TaskRecord } from '../../types';
import { PROVIDER_IDS } from '../../providers';

export const COORDINATOR_ID = 'nexus:coordinator';
export const laneId = (provider: string) => `lane:${provider}`;

const LANE_X = 340;
const TASK_X0 = 700;
const COL_W = 300;
const ROW_H = 118;
const LANE_GAP = 60;

export type XY = { x: number; y: number };

/** Task depth within the dependency DAG (0 = no dependencies). Cycles are cut safely. */
export function taskDepths(tasks: TaskRecord[]): Map<string, number> {
  const byId = new Map(tasks.map((t) => [t.id, t]));
  const depth = new Map<string, number>();
  const visit = (id: string, seen: Set<string>): number => {
    const known = depth.get(id);
    if (known !== undefined) return known;
    if (seen.has(id)) return 0;
    seen.add(id);
    const t = byId.get(id);
    const deps = (t?.dependencies ?? []).filter((d) => byId.has(d));
    const d = deps.length === 0 ? 0 : 1 + Math.max(...deps.map((dep) => visit(dep, seen)));
    depth.set(id, d);
    return d;
  };
  for (const t of tasks) visit(t.id, new Set());
  return depth;
}

/**
 * Deterministic auto-layout: coordinator hub on the left, one horizontal worker lane per provider,
 * tasks placed in their provider's lane by DAG depth (columns) and stacked within a column.
 */
export function layoutGraph(tasks: TaskRecord[]): Record<string, XY> {
  const depth = taskDepths(tasks);
  const pos: Record<string, XY> = {};
  let cursorY = 0;
  const laneCenters: number[] = [];
  for (const provider of PROVIDER_IDS) {
    const mine = tasks.filter((t) => t.provider === provider);
    const perColumn = new Map<number, number>();
    for (const t of mine) {
      const col = depth.get(t.id) ?? 0;
      const row = perColumn.get(col) ?? 0;
      perColumn.set(col, row + 1);
      pos[t.id] = { x: TASK_X0 + col * COL_W, y: cursorY + row * ROW_H };
    }
    const rows = Math.max(1, ...perColumn.values());
    const height = rows * ROW_H;
    const center = cursorY + (height - ROW_H) / 2;
    pos[laneId(provider)] = { x: LANE_X, y: center + 10 };
    laneCenters.push(center + 10);
    cursorY += height + LANE_GAP;
  }
  const mid = laneCenters.reduce((a, b) => a + b, 0) / laneCenters.length;
  pos[COORDINATOR_ID] = { x: 0, y: mid - 8 };
  return pos;
}
