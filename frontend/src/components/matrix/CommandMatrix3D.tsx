import { Suspense, useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Grid, Html, OrbitControls } from '@react-three/drei';
import * as THREE from 'three';
import { COORDINATOR_HEX, PROVIDER_HEX } from '../../providers';
import type { ProviderId } from '../../types';
import { CORE_STATE_STYLE, type ConduitModel, type CoreModel, type CoreState, type MatrixModel } from './matrixModel';

const OBSIDIAN = '#07090D';
const STEEL = '#1f2a3c';
const STEEL_EDGE = '#2a3447';
const WARN = '#FBBF24';
const BAD = '#F87171';
const MUTED = '#6B7280';

const CAMERA_HOME: [number, number, number] = [0, 8.5, 17.5];
const TARGET_HOME: [number, number, number] = [0, 1, -0.5];

interface Look {
  accent: string;
  glow: number;
  moving: boolean;
}

/** Visual treatment per honest state: only ACTIVE glows hard and moves. */
export function lookFor(state: CoreState, hex: string): Look {
  switch (state) {
    case 'ACTIVE':
      return { accent: hex, glow: 1.15, moving: true };
    case 'READY':
      return { accent: hex, glow: 0.4, moving: false };
    case 'STANDBY':
      return { accent: hex, glow: 0.16, moving: false };
    case 'QUOTA_HIT':
      return { accent: BAD, glow: 0.35, moving: false };
    case 'AUTH_REQUIRED':
    case 'PAUSED':
      return { accent: WARN, glow: 0.22, moving: false };
    default:
      return { accent: MUTED, glow: 0.05, moving: false };
  }
}

function Steel({ emissive = '#000000', glow = 0, color = STEEL }: { emissive?: string; glow?: number; color?: string }) {
  return <meshStandardMaterial color={color} metalness={0.4} roughness={0.5} emissive={emissive} emissiveIntensity={glow} />;
}

function Pedestal({ accent, glow, radius = 2 }: { accent: string; glow: number; radius?: number }) {
  return (
    <group>
      <mesh position={[0, 0.06, 0]}>
        <cylinderGeometry args={[radius, radius + 0.15, 0.12, 48]} />
        <Steel color="#18202e" />
      </mesh>
      <mesh position={[0, 0.125, 0]} rotation={[-Math.PI / 2, 0, 0]}>
        <ringGeometry args={[radius - 0.18, radius - 0.1, 64]} />
        <meshBasicMaterial color={accent} transparent opacity={0.15 + glow * 0.5} />
      </mesh>
    </group>
  );
}

/* ---------------------------------------------------------------- hub */
function Hub({ animate }: { animate: boolean }) {
  const a = useRef<THREE.Mesh>(null);
  const b = useRef<THREE.Mesh>(null);
  const c = useRef<THREE.Mesh>(null);
  useFrame((_s, dt) => {
    if (!animate) return;
    if (a.current) a.current.rotation.x += dt * 0.7;
    if (b.current) b.current.rotation.y += dt * 0.5;
    if (c.current) c.current.rotation.z += dt * 0.9;
  });
  return (
    <group>
      <Pedestal accent={COORDINATOR_HEX} glow={0.2} radius={1.6} />
      <group position={[0, 1.5, 0]}>
        <mesh ref={a}>
          <torusGeometry args={[1.15, 0.045, 12, 72]} />
          <Steel color="#3b4558" />
        </mesh>
        <mesh ref={b} rotation={[Math.PI / 2, 0, 0]}>
          <torusGeometry args={[0.88, 0.045, 12, 72]} />
          <Steel color="#4b566b" />
        </mesh>
        <mesh ref={c}>
          <torusGeometry args={[0.62, 0.04, 12, 72]} />
          <Steel color="#5b6780" />
        </mesh>
        <mesh>
          <icosahedronGeometry args={[0.34, 1]} />
          <Steel color="#cbd5e1" emissive={COORDINATOR_HEX} glow={0.55} />
        </mesh>
        <pointLight color={COORDINATOR_HEX} intensity={0.9} distance={7} />
      </group>
    </group>
  );
}

/* --------------------------------------------------------------- cores */
function ClaudeCore({ look, animate }: { look: Look; animate: boolean }) {
  const r1 = useRef<THREE.Mesh>(null);
  const r2 = useRef<THREE.Mesh>(null);
  useFrame((_s, dt) => {
    if (!animate || !look.moving) return;
    if (r1.current) r1.current.rotation.z += dt * 0.9;
    if (r2.current) r2.current.rotation.z -= dt * 0.6;
  });
  const slabs = [
    { y: 0.4, w: 2.4, d: 1.7 },
    { y: 0.95, w: 2.15, d: 1.55 },
    { y: 1.5, w: 1.9, d: 1.4 },
    { y: 2.05, w: 1.65, d: 1.25 },
  ];
  return (
    <group>
      <Pedestal accent={look.accent} glow={look.glow} />
      {slabs.map((s, i) => (
        <group key={i} position={[0, s.y, 0]}>
          <mesh>
            <boxGeometry args={[s.w, 0.42, s.d]} />
            <Steel />
          </mesh>
          <mesh position={[0, 0, s.d / 2 + 0.006]}>
            <boxGeometry args={[s.w * 0.7, 0.045, 0.012]} />
            <meshStandardMaterial color={look.accent} emissive={look.accent} emissiveIntensity={0.25 + look.glow * (0.6 + i * 0.12)} />
          </mesh>
        </group>
      ))}
      <group position={[0, 1.25, 0]}>
        <mesh ref={r1} rotation={[Math.PI / 2.4, 0, 0]}>
          <torusGeometry args={[2.05, 0.022, 8, 96]} />
          <meshBasicMaterial color={look.accent} transparent opacity={0.2 + look.glow * 0.5} />
        </mesh>
        <mesh ref={r2} rotation={[Math.PI / 1.8, 0.5, 0]}>
          <torusGeometry args={[2.4, 0.018, 8, 96]} />
          <meshBasicMaterial color={look.accent} transparent opacity={0.12 + look.glow * 0.4} />
        </mesh>
      </group>
      <pointLight position={[0, 2.4, 0]} color={look.accent} intensity={look.glow * 1.6} distance={8} />
    </group>
  );
}

function AntigravityCore({ look, animate }: { look: Look; animate: boolean }) {
  const cage = useRef<THREE.Group>(null);
  const inner = useRef<THREE.Group>(null);
  const edges = useMemo(() => new THREE.EdgesGeometry(new THREE.BoxGeometry(2.3, 2.3, 2.3)), []);
  const edgesInner = useMemo(() => new THREE.EdgesGeometry(new THREE.BoxGeometry(1.35, 1.35, 1.35)), []);
  useEffect(() => () => { edges.dispose(); edgesInner.dispose(); }, [edges, edgesInner]);
  useFrame((_s, dt) => {
    if (!animate || !look.moving) return;
    if (cage.current) cage.current.rotation.y += dt * 0.25;
    if (inner.current) inner.current.rotation.set(inner.current.rotation.x + dt * 0.6, inner.current.rotation.y - dt * 0.4, 0);
  });
  return (
    <group>
      <Pedestal accent={look.accent} glow={look.glow} />
      <group position={[0, 1.65, 0]}>
        <group ref={cage}>
          <lineSegments geometry={edges}>
            <lineBasicMaterial color={look.accent} transparent opacity={0.45 + look.glow * 0.4} />
          </lineSegments>
          <mesh>
            <boxGeometry args={[2.3, 2.3, 2.3]} />
            <meshStandardMaterial color="#0b1118" transparent opacity={0.2} metalness={0.4} roughness={0.35} />
          </mesh>
        </group>
        <group ref={inner}>
          <lineSegments geometry={edgesInner}>
            <lineBasicMaterial color={look.accent} transparent opacity={0.3 + look.glow * 0.3} />
          </lineSegments>
        </group>
        <mesh>
          <icosahedronGeometry args={[0.46, 2]} />
          <meshStandardMaterial color="#e6f6ff" emissive={look.accent} emissiveIntensity={0.2 + look.glow * 1.1} />
        </mesh>
        <pointLight color={look.accent} intensity={look.glow * 2.2} distance={9} />
      </group>
    </group>
  );
}

const VOXELS: Array<[number, number, number]> = (() => {
  const out: Array<[number, number, number]> = [];
  for (let x = 0; x < 3; x++)
    for (let y = 0; y < 3; y++)
      for (let z = 0; z < 3; z++) if ((x + 2 * y + z) % 5 !== 4) out.push([x - 1, y, z - 1]);
  return out;
})();

function CodexCore({ look, animate }: { look: Look; animate: boolean }) {
  const mesh = useRef<THREE.InstancedMesh>(null);
  const dummy = useMemo(() => new THREE.Object3D(), []);
  const place = (t: number) => {
    const m = mesh.current;
    if (!m) return;
    VOXELS.forEach(([x, y, z], i) => {
      const lift = look.moving ? Math.sin(t * 2.2 + i * 0.7) * 0.05 : 0;
      dummy.position.set(x * 0.72, 0.6 + y * 0.72 + lift, z * 0.72);
      const s = look.moving ? 1 + Math.sin(t * 2.2 + i * 0.7) * 0.04 : 1;
      dummy.scale.setScalar(s);
      dummy.updateMatrix();
      m.setMatrixAt(i, dummy.matrix);
    });
    m.instanceMatrix.needsUpdate = true;
  };
  useLayoutEffect(() => place(0));
  useFrame((s) => {
    if (animate && look.moving) place(s.clock.elapsedTime);
  });
  return (
    <group>
      <Pedestal accent={look.accent} glow={look.glow} />
      <instancedMesh ref={mesh} args={[undefined, undefined, VOXELS.length]}>
        <boxGeometry args={[0.6, 0.6, 0.6]} />
        <meshStandardMaterial color={STEEL} metalness={0.4} roughness={0.5} emissive={look.accent} emissiveIntensity={0.05 + look.glow * 0.45} />
      </instancedMesh>
      <pointLight position={[0, 1.8, 0]} color={look.accent} intensity={look.glow * 1.6} distance={8} />
    </group>
  );
}

/* ------------------------------------------------------------- conduits */
function pointOf(id: ProviderId | 'hub', model: MatrixModel): THREE.Vector3 {
  if (id === 'hub') return new THREE.Vector3(model.hubPosition[0], 1.2, model.hubPosition[2]);
  const c = model.cores.find((x) => x.id === id)!;
  return new THREE.Vector3(c.position[0], 1.2, c.position[2]);
}

function Conduit({ conduit, model, animate }: { conduit: ConduitModel; model: MatrixModel; animate: boolean }) {
  const from = pointOf(conduit.from, model);
  const to = pointOf(conduit.to, model);
  const arc = conduit.kind === 'dispatch' ? 0.25 : conduit.kind === 'bus' ? 2.3 : 3.0;
  const curve = useMemo(() => {
    const mid = from.clone().lerp(to, 0.5);
    mid.y += arc;
    return new THREE.CatmullRomCurve3([from, mid, to]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [from.x, from.y, from.z, to.x, to.y, to.z, arc]);
  const tube = useMemo(() => new THREE.TubeGeometry(curve, 56, conduit.kind === 'handoff' ? 0.07 : 0.045, 8, false), [curve, conduit.kind]);
  useEffect(() => () => tube.dispose(), [tube]);

  const toHex = conduit.to === 'hub' ? COORDINATOR_HEX : PROVIDER_HEX[conduit.to];
  const fromHex = conduit.from === 'hub' ? COORDINATOR_HEX : PROVIDER_HEX[conduit.from];
  const color = conduit.kind === 'dispatch' ? toHex : conduit.live ? toHex : fromHex;
  const pulses = useRef<Array<THREE.Mesh | null>>([]);
  const COUNT = conduit.kind === 'handoff' ? 4 : 3;
  const place = (t: number) => {
    pulses.current.forEach((m, i) => {
      if (!m) return;
      const u = animate ? (t * (conduit.kind === 'handoff' ? 0.45 : 0.3) + i / COUNT) % 1 : (i + 0.5) / COUNT;
      m.position.copy(curve.getPoint(u));
    });
  };
  useLayoutEffect(() => place(0));
  useFrame((s) => {
    if (animate && conduit.live) place(s.clock.elapsedTime);
  });
  return (
    <group>
      <mesh geometry={tube}>
        <meshStandardMaterial
          color="#0f1520"
          metalness={0.4}
          roughness={0.5}
          emissive={color}
          emissiveIntensity={conduit.live ? 0.55 : conduit.kind === 'bus' ? 0.07 : 0.12}
          transparent
          opacity={conduit.kind === 'bus' && !conduit.live ? 0.55 : 0.95}
        />
      </mesh>
      {conduit.live &&
        Array.from({ length: COUNT }, (_, i) => (
          <mesh key={i} ref={(el) => { pulses.current[i] = el; }}>
            <sphereGeometry args={[conduit.kind === 'handoff' ? 0.15 : 0.1, 12, 12]} />
            <meshBasicMaterial color={conduit.kind === 'handoff' ? '#ffffff' : color} />
          </mesh>
        ))}
    </group>
  );
}

/* --------------------------------------------------------------- pins */
function CorePin({ core, onSelect, selected }: { core: CoreModel; onSelect: (id: ProviderId) => void; selected: boolean }) {
  const style = CORE_STATE_STYLE[core.state];
  const hex = PROVIDER_HEX[core.id];
  const tone = {
    live: 'border-white/30 bg-white/10 text-white',
    ok: 'border-emerald-400/40 bg-emerald-400/10 text-emerald-300',
    idle: 'border-white/15 bg-white/5 text-zinc-300',
    warn: 'border-amber-400/40 bg-amber-400/10 text-amber-300',
    bad: 'border-red-400/40 bg-red-400/10 text-red-300',
    unknown: 'border-white/15 bg-white/5 text-zinc-400',
  }[style.tone];
  return (
    <Html position={[0, 3.55, 0]} center distanceFactor={9.5} zIndexRange={[20, 0]}>
      <button
        type="button"
        data-testid={`core-pin-${core.id}`}
        aria-label={`Inspect ${core.id} core, ${style.label}`}
        onClick={() => onSelect(core.id)}
        className="pointer-events-auto w-44 select-none border bg-[#0D1119]/90 px-2.5 py-2 text-left font-mono shadow-[0_8px_24px_-8px_rgba(0,0,0,0.9)] backdrop-blur-md"
        style={{ borderColor: selected ? hex : 'rgba(255,255,255,0.1)', borderTopColor: hex, borderTopWidth: 2 }}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="text-[11px] font-bold tracking-wider" style={{ color: hex }}>
            {String(core.rank).padStart(2, '0')} | {core.id.toUpperCase()}
          </span>
          <span className={`border px-1 text-[9px] ${tone}`}>{style.label}</span>
        </div>
        <div className="mt-1.5 space-y-0.5 text-[10px] text-zinc-400">
          <div className="truncate">
            task <span className="text-zinc-200">{core.activeTaskId ?? '—'}</span>
          </div>
          <div className="truncate">
            wt <span className="text-zinc-300">{core.worktree ? core.worktree.split(/[\\/]/).slice(-2).join('/') : '—'}</span>
          </div>
          <div className="tabular-nums">
            RUN {core.running} · Q {core.queued}
          </div>
        </div>
      </button>
    </Html>
  );
}

function HubPin({ label }: { label: string }) {
  return (
    <Html position={[0, 0.02, 2.4]} center distanceFactor={9.5} zIndexRange={[20, 0]}>
      <div className="pointer-events-none w-48 select-none border border-white/10 bg-[#0D1119]/90 px-2.5 py-1.5 text-center font-mono backdrop-blur-md">
        <div className="text-[10px] font-bold tracking-[0.18em] text-zinc-200">NEXUS COORDINATION HUB</div>
        <div className="mt-0.5 text-[9px] text-zinc-500">{label}</div>
      </div>
    </Html>
  );
}

/* --------------------------------------------------------------- scene */
function CameraRig({ resetSignal }: { resetSignal: number }) {
  const { camera, invalidate } = useThree();
  const controls = useThree((s) => s.controls) as unknown as { target: THREE.Vector3; update: () => void } | null;
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    camera.position.set(...CAMERA_HOME);
    if (controls) {
      controls.target.set(...TARGET_HOME);
      controls.update();
    }
    invalidate();
  }, [resetSignal, camera, controls, invalidate]);
  return null;
}

export interface CommandMatrix3DProps {
  model: MatrixModel;
  hubLabel: string;
  animate: boolean;
  autoOrbit: boolean;
  resetSignal: number;
  selectedProvider: string | null;
  onSelectProvider: (id: ProviderId) => void;
  onContextLost: () => void;
}

export default function CommandMatrix3D(props: CommandMatrix3DProps) {
  const { model, animate } = props;
  return (
    <Canvas
      frameloop={animate ? 'always' : 'demand'}
      dpr={[1, 1.75]}
      camera={{ position: CAMERA_HOME, fov: 42, near: 0.1, far: 120 }}
      gl={{ antialias: true, powerPreference: 'high-performance' }}
      onCreated={({ gl }) => {
        gl.domElement.addEventListener('webglcontextlost', (e) => {
          e.preventDefault();
          props.onContextLost();
        });
      }}
    >
      <color attach="background" args={[OBSIDIAN]} />
      <fog attach="fog" args={[OBSIDIAN, 20, 52]} />
      <ambientLight intensity={0.8} />
      <hemisphereLight args={["#9fb3cf", "#0a0e14", 0.9]} />
      <directionalLight position={[6, 12, 8]} intensity={1.6} color="#dbe4f1" />
      <directionalLight position={[-8, 6, -6]} intensity={0.6} color="#7f93b3" />
      <Suspense fallback={null}>
        <Grid
          position={[0, -0.01, 0]}
          args={[60, 60]}
          cellSize={1}
          cellThickness={0.6}
          cellColor="#161d2a"
          sectionSize={5}
          sectionThickness={1}
          sectionColor={STEEL_EDGE}
          fadeDistance={38}
          fadeStrength={1.5}
          infiniteGrid
        />
        <group position={model.hubPosition}>
          <Hub animate={animate} />
        </group>
        <group position={model.hubPosition}>
          <HubPin label={props.hubLabel} />
        </group>
        {model.cores.map((core) => {
          const look = lookFor(core.state, PROVIDER_HEX[core.id]);
          return (
            <group key={core.id} position={core.position}>
              {core.id === 'claude' && <ClaudeCore look={look} animate={animate} />}
              {core.id === 'antigravity' && <AntigravityCore look={look} animate={animate} />}
              {core.id === 'codex' && <CodexCore look={look} animate={animate} />}
              <CorePin core={core} onSelect={props.onSelectProvider} selected={props.selectedProvider === core.id} />
            </group>
          );
        })}
        {model.conduits.map((c) => (
          <Conduit key={c.id} conduit={c} model={model} animate={animate} />
        ))}
      </Suspense>
      <OrbitControls
        makeDefault
        enableDamping
        dampingFactor={0.08}
        autoRotate={props.autoOrbit && animate}
        autoRotateSpeed={0.5}
        minDistance={6}
        maxDistance={34}
        maxPolarAngle={Math.PI / 2.1}
        target={TARGET_HOME}
      />
      <CameraRig resetSignal={props.resetSignal} />
    </Canvas>
  );
}
