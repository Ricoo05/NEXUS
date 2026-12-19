import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { allProviders, task } from '../../test/fixtures';
import { ViewportShell } from './ViewportShell';

const webgl = vi.hoisted(() => ({ available: true, throwInScene: false }));

vi.mock('./webgl', async (orig) => ({ ...(await orig<typeof import('./webgl')>()), webglAvailable: () => webgl.available }));

// WebGL is replaced by a stand-in so the shell's selection/fallback logic is testable without a GPU.
vi.mock('./CommandMatrix3D', () => ({
  default: (props: { onSelectProvider: (id: 'claude') => void; onContextLost: () => void; hubLabel: string }) => {
    if (webgl.throwInScene) throw new Error('shader compile failed');
    return (
      <div data-testid="scene-stub">
        <span>{props.hubLabel}</span>
        <button type="button" onClick={() => props.onSelectProvider('claude')}>pin-claude</button>
        <button type="button" onClick={props.onContextLost}>lose-context</button>
      </div>
    );
  },
}));

const baseProps = {
  providers: allProviders(),
  tasks: [task('t1', 'claude', 'running')],
  order: ['claude', 'antigravity', 'codex'] as ('claude' | 'antigravity' | 'codex')[],
  failover: null,
  projectId: 'all-projects',
  projectLabel: '@all-projects',
  hubLabel: '3-WAY SPLIT · 3/3 ELIGIBLE',
  dispatchReady: false,
  dispatchReason: 'isolation_unavailable',
  fitSignal: 0,
  onReassign: vi.fn(),
  onCancel: vi.fn(),
  selectedTask: null,
  onSelectTask: vi.fn(),
  onMode: vi.fn(),
};

describe('3D viewport shell', () => {
  beforeEach(() => {
    webgl.available = true;
    webgl.throwInScene = false;
    vi.spyOn(console, 'error').mockImplementation(() => undefined);
  });

  it('renders the 3D scene when WebGL works, with camera controls', async () => {
    render(<ViewportShell {...baseProps} mode="3d" />);
    expect(await screen.findByTestId('scene-stub')).toBeTruthy();
    expect(screen.getByText(/ORCHESTRATION VIEWPORT · 3D/)).toBeTruthy();
    expect(screen.getByRole('button', { name: /Reset Camera/i })).toBeTruthy();
    const orbit = screen.getByRole('button', { name: /Auto-Orbit/i });
    expect(orbit.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(orbit);
    expect(orbit.getAttribute('aria-pressed')).toBe('true');
  });

  it('opens the Core & Task Inspector drawer when a core pin is clicked', async () => {
    render(<ViewportShell {...baseProps} mode="3d" />);
    fireEvent.click(await screen.findByText('pin-claude'));
    expect(await screen.findByText('Worker lane')).toBeTruthy();
    expect(screen.getAllByText(/claude/i).length).toBeGreaterThan(0);
  });

  it('falls back to the 2D tactical view when WebGL is unavailable, explaining why', () => {
    webgl.available = false;
    render(<ViewportShell {...baseProps} mode="3d" />);
    expect(screen.queryByTestId('scene-stub')).toBeNull();
    expect(screen.getByTestId('viewport-fallback').textContent).toMatch(/3D unavailable/);
    expect(screen.getByText(/TACTICAL VIEW · 2D/)).toBeTruthy();
  });

  it('drops to 2D when the 3D tree throws (ErrorBoundary) instead of crashing the app', async () => {
    webgl.throwInScene = true;
    render(<ViewportShell {...baseProps} mode="3d" />);
    await waitFor(() => expect(screen.getByTestId('viewport-fallback').textContent).toMatch(/shader compile failed/));
    expect(screen.getByText(/TACTICAL VIEW · 2D/)).toBeTruthy();
  });

  it('drops to 2D when the WebGL context is lost', async () => {
    render(<ViewportShell {...baseProps} mode="3d" />);
    fireEvent.click(await screen.findByText('lose-context'));
    await waitFor(() => expect(screen.getByTestId('viewport-fallback').textContent).toMatch(/context lost/));
  });

  it('honours an explicit 2D choice without ever mounting the 3D scene', () => {
    render(<ViewportShell {...baseProps} mode="2d" />);
    expect(screen.queryByTestId('scene-stub')).toBeNull();
    expect(screen.queryByTestId('viewport-fallback')).toBeNull();
    expect(screen.getByRole('button', { name: '3D' })).toBeTruthy();
  });
});
