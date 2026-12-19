import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { allProviders, manifest } from '../test/fixtures';
import type { AuthCheckReport, NexusSettings } from '../types';
import { CommandPalette, type PaletteActions } from './CommandPalette';
import { ComposerDock } from './ComposerDock';
import { FailoverSequencer } from './FailoverSequencer';
import { HudBar } from './HudBar';
import { LogDrawer } from './LogDrawer';
import { ALL_PROJECTS, ProjectExplorer } from './ProjectExplorer';
import { QuotaMeter } from './QuotaMeter';
import { WorkloadPanel } from './WorkloadPanel';

const settings = { routing_mode: 'autonomous', auto_failover: true, quota_warning_pct: 20, quota_critical_pct: 10 } as NexusSettings;
const order = ['claude', 'antigravity', 'codex'] as ('claude' | 'antigravity' | 'codex')[];

describe('honest quota telemetry', () => {
  it('shows UNKNOWN (never a number) when the backend has no real quota', () => {
    render(<QuotaMeter pct={null} />);
    expect(screen.getByTestId('quota-unknown')).toBeTruthy();
    expect(screen.queryByTestId('quota-known')).toBeNull();
    expect(screen.getByText('UNKNOWN')).toBeTruthy();
  });

  it('shows the arc and percentage only for real telemetry', () => {
    render(<QuotaMeter pct={64} />);
    expect(screen.getByTestId('quota-known')).toBeTruthy();
    expect(screen.getByText(/64/)).toBeTruthy();
    expect(screen.queryByTestId('quota-unknown')).toBeNull();
  });

  it('failover sequencer renders UNKNOWN for providers without telemetry and a real gauge for one with it', () => {
    const providers = allProviders({ codex: { quota_remaining_pct: 18, confidence: 'cli_observed' } });
    render(<FailoverSequencer order={order} providers={providers} authReports={{}} settings={settings} onReorder={vi.fn()} overridden={false} />);
    expect(within(screen.getByTestId('seq-claude')).getByTestId('quota-unknown')).toBeTruthy();
    expect(within(screen.getByTestId('seq-antigravity')).getByTestId('quota-unknown')).toBeTruthy();
    expect(within(screen.getByTestId('seq-codex')).getByTestId('quota-known')).toBeTruthy();
  });
});

describe('failover chain sequencer', () => {
  it('lists the chain as 01 | CLAUDE, 02 | ANTIGRAVITY, 03 | CODEX with the proactive thresholds and ARMED status', () => {
    render(<FailoverSequencer order={order} providers={allProviders()} authReports={{}} settings={settings} onReorder={vi.fn()} overridden={false} />);
    expect(screen.getByText('01 | CLAUDE')).toBeTruthy();
    expect(screen.getByText('02 | ANTIGRAVITY')).toBeTruthy();
    expect(screen.getByText('03 | CODEX')).toBeTruthy();
    expect(screen.getByText(/20% \/ 10% PROACTIVE THRESHOLDS/)).toBeTruthy();
    expect(screen.getByTestId('failover-status').textContent).toBe('ARMED');
  });

  it('one-click promote persists the new order', () => {
    const onReorder = vi.fn();
    render(<FailoverSequencer order={order} providers={allProviders()} authReports={{}} settings={settings} onReorder={onReorder} overridden={false} />);
    fireEvent.click(screen.getByRole('button', { name: 'Promote codex to primary' }));
    expect(onReorder).toHaveBeenLastCalledWith(['codex', 'claude', 'antigravity']);
    expect(screen.getByText('01 | CODEX')).toBeTruthy();
  });

  it('demote moves a provider later', () => {
    const onReorder = vi.fn();
    render(<FailoverSequencer order={order} providers={allProviders()} authReports={{}} settings={settings} onReorder={onReorder} overridden={false} />);
    fireEvent.click(screen.getByRole('button', { name: 'Move claude later' }));
    expect(onReorder).toHaveBeenLastCalledWith(['antigravity', 'claude', 'codex']);
  });

  it('never claims ARMED without a second eligible provider or with auto-failover off', () => {
    const solo = allProviders({ antigravity: { state: 'quota_exhausted' }, codex: { state: 'offline' } });
    const { unmount } = render(<FailoverSequencer order={order} providers={solo} authReports={{}} settings={settings} onReorder={vi.fn()} overridden={false} />);
    expect(screen.getByTestId('failover-status').textContent).toBe('NO TARGET');
    unmount();
    render(<FailoverSequencer order={order} providers={allProviders()} authReports={{}} settings={{ ...settings, auto_failover: false }} onReorder={vi.fn()} overridden={false} />);
    expect(screen.getByTestId('failover-status').textContent).toBe('MANUAL');
  });

  it('shows signed_in / AppContainer pills only from a real check report', () => {
    const report = { provider: 'claude', authentication: 'signed_in', appcontainer_sid: 'S-1-15-2-1' } as AuthCheckReport;
    render(<FailoverSequencer order={order} providers={allProviders({ claude: { authentication: 'unknown' } })} authReports={{ claude: report }} settings={settings} onReorder={vi.fn()} overridden={false} />);
    const claude = within(screen.getByTestId('seq-claude'));
    expect(claude.getByText('signed_in')).toBeTruthy();
    expect(claude.getByText('AppContainer')).toBeTruthy();
    expect(within(screen.getByTestId('seq-codex')).getByText('AppContainer: unverified')).toBeTruthy();
  });
});

describe('workload and isolation telemetry', () => {
  it('shows the exact --check fields, and "not checked" until a real report exists', () => {
    const report = {
      provider: 'claude', authentication: 'signed_in', profile_name: 'nexus.auth.claude',
      appcontainer_sid: 'S-1-15-2-1111111111-2222222222-3333333333-4444444444', credentials_copied: false, paid_api_env_stripped: true,
    } as AuthCheckReport;
    render(<WorkloadPanel tasks={[]} providers={allProviders()} authReports={{ claude: report }} onRunCheck={vi.fn()} checking={false} />);
    const claude = within(screen.getByTestId('isolation-claude'));
    expect(claude.getByText('nexus.auth.claude')).toBeTruthy();
    expect(claude.getByText('true')).toBeTruthy();
    expect(claude.getByText('false')).toBeTruthy();
    expect(within(screen.getByTestId('isolation-codex')).getAllByText('not checked').length).toBeGreaterThanOrEqual(3);
  });
});

describe('project explorer', () => {
  const projects = [
    manifest('NEXUS', { is_self: true, git_branch: 'nexus/claude/provider-claude', is_dirty: true, detected_stack: ['python', 'fastapi'], worktrees: [{ path: 'a', branch: 'x', is_main: true, exists: true }, { path: 'b', branch: 'y', is_main: false, exists: true }] }),
    manifest('finos-core', { git_branch: 'develop' }),
    manifest('omnis-ray', { origin_source: 'antigravity', is_dirty: null, detected_stack: ['rust'] }),
  ];
  const props = { projects, total: 3, roots: [], active: ALL_PROJECTS, onActive: vi.fn(), onRescan: vi.fn(), rescanning: false, lastScannedAt: null, onSync: vi.fn() };

  it('shows origin badges, branch, dirty state and stack tags', () => {
    render(<ProjectExplorer {...props} />);
    const nexus = within(screen.getByTestId('project-nexus'));
    expect(nexus.getByText('NEXUS', { selector: 'span.border' })).toBeTruthy();
    expect(nexus.getByLabelText('uncommitted changes')).toBeTruthy();
    expect(nexus.getByText('python')).toBeTruthy();
    expect(within(screen.getByTestId('project-finos-core')).getByText('CODEX')).toBeTruthy();
    expect(within(screen.getByTestId('project-omnis-ray')).getByText('ANTIGRAVITY')).toBeTruthy();
    expect(within(screen.getByTestId('project-omnis-ray')).getByLabelText('git state unknown')).toBeTruthy();
  });

  it('searches instantly and selects a project or ALL PROJECTS', () => {
    const onActive = vi.fn();
    render(<ProjectExplorer {...props} onActive={onActive} />);
    fireEvent.change(screen.getByLabelText('Search projects'), { target: { value: 'rust' } });
    expect(screen.queryByTestId('project-finos-core')).toBeNull();
    fireEvent.click(screen.getByTestId('project-omnis-ray'));
    expect(onActive).toHaveBeenCalledWith('omnis-ray');
    fireEvent.click(screen.getByRole('button', { name: /ALL PROJECTS/ }));
    expect(onActive).toHaveBeenCalledWith(ALL_PROJECTS);
  });

  it('rescan button triggers a scan', () => {
    const onRescan = vi.fn();
    render(<ProjectExplorer {...props} onRescan={onRescan} />);
    fireEvent.click(screen.getByRole('button', { name: /Rescan workspace projects/ }));
    expect(onRescan).toHaveBeenCalled();
  });

  it('sync is opt-in: preview first, nothing is written until APPLY', async () => {
    const onSync = vi.fn(async (_id: string, dry: boolean) => ({
      project_id: 'finos-core', dry_run: dry, agents_md_limit_bytes: 24576,
      files: [{ file: 'AGENTS.md', action: 'created' }, { file: 'CLAUDE.md', action: 'appended' }],
      changed: dry ? [] : ['AGENTS.md', 'CLAUDE.md'],
    }));
    render(<ProjectExplorer {...props} active="finos-core" onSync={onSync} />);
    fireEvent.click(screen.getByRole('button', { name: /Sync AGENTS.md \/ CLAUDE.md/ }));
    await waitFor(() => expect(screen.getByTestId('sync-preview')).toBeTruthy());
    expect(onSync).toHaveBeenCalledTimes(1);
    expect(onSync).toHaveBeenLastCalledWith('finos-core', true);
    expect(screen.getByText(/Preview — nothing written yet/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'APPLY' }));
    await waitFor(() => expect(onSync).toHaveBeenLastCalledWith('finos-core', false));
    expect(await screen.findByText('Synced:')).toBeTruthy();
  });

  it('has an empty state that points at Rescan', () => {
    render(<ProjectExplorer {...props} projects={[]} total={0} />);
    expect(screen.getByText(/No projects indexed yet/)).toBeTruthy();
  });
});

describe('composer dock', () => {
  const dock = (over: Record<string, unknown> = {}) => (
    <ComposerDock
      prompt="ship it"
      onPrompt={vi.fn()}
      onDispatch={vi.fn()}
      routingMode="autonomous"
      onRoutingMode={vi.fn()}
      projects={[{ id: ALL_PROJECTS, label: '@all-projects' }, { id: 'finos-core', label: '@finos-core' }]}
      project={ALL_PROJECTS}
      onProject={vi.fn()}
      dispatchReady={false}
      dispatchReason="isolation_unavailable"
      {...over}
    />
  );

  it('Ctrl+Enter dispatches', () => {
    const onDispatch = vi.fn();
    render(dock({ onDispatch }));
    fireEvent.keyDown(screen.getByLabelText('Task prompt'), { key: 'Enter', ctrlKey: true });
    expect(onDispatch).toHaveBeenCalledTimes(1);
  });

  it('routing selector maps to real backend modes', () => {
    const onRoutingMode = vi.fn();
    render(dock({ onRoutingMode }));
    fireEvent.click(screen.getByRole('radio', { name: 'Failover Chain' }));
    fireEvent.click(screen.getByRole('radio', { name: 'Claude' }));
    fireEvent.click(screen.getByRole('radio', { name: 'Auto 3-Way' }));
    expect(onRoutingMode.mock.calls.map((c) => c[0])).toEqual(['failover_chain', 'claude_priority', 'autonomous']);
    expect(screen.getByRole('radio', { name: 'Auto 3-Way' }).getAttribute('aria-checked')).toBe('true');
  });

  it('targets @project or @all-projects and is honest that dispatch only plans while fail-closed', () => {
    const onProject = vi.fn();
    render(dock({ onProject }));
    fireEvent.change(screen.getByLabelText('Target project'), { target: { value: 'finos-core' } });
    expect(onProject).toHaveBeenCalledWith('finos-core');
    expect(screen.getByText(/plans only · isolation_unavailable/)).toBeTruthy();
  });
});

describe('top command matrix bar', () => {
  const bar = (over: Record<string, unknown> = {}) => (
    <HudBar
      status={null}
      backendOk
      stream="sse"
      mode="3-Way Split"
      projectLabel="@finos-core"
      projectCount={42}
      viewport="3d"
      onViewport={vi.fn()}
      onPalette={vi.fn()}
      onProjectPill={vi.fn()}
      onRefresh={vi.fn()}
      onControl={vi.fn()}
      {...over}
    />
  );

  it('is a Tauri drag region and shows ONLINE, project pill with total, routing badge and palette trigger', () => {
    const { container } = render(bar());
    expect(container.querySelector('header')?.hasAttribute('data-tauri-drag-region')).toBe(true);
    expect(screen.getByText('ONLINE')).toBeTruthy();
    expect(screen.getByTestId('project-pill').textContent).toContain('@finos-core');
    expect(screen.getByTestId('project-pill').textContent).toContain('/ 42');
    expect(screen.getByTestId('exec-mode').textContent).toBe('3-WAY ORCHESTRATION');
    expect(screen.getByRole('button', { name: /Open command palette/ }).textContent).toContain('Ctrl+K');
  });

  it('reports OFFLINE honestly and toggles the viewport', () => {
    const onViewport = vi.fn();
    render(bar({ backendOk: false, onViewport, mode: 'Halted' }));
    expect(screen.getByText('OFFLINE')).toBeTruthy();
    expect(screen.getByTestId('exec-mode').textContent).toBe('HALTED');
    fireEvent.click(screen.getByRole('button', { name: 'Switch to 2D viewport' }));
    expect(onViewport).toHaveBeenCalledWith('2d');
  });

  it('does not render native window controls in a plain browser', () => {
    render(bar());
    expect(screen.queryByRole('button', { name: 'Close window' })).toBeNull();
  });
});

describe('command palette', () => {
  const actions = (): PaletteActions => ({
    dispatchNewTask: vi.fn(), runHealthCheck: vi.fn(), simulateFailover: vi.fn(), toggleConsole: vi.fn(),
    setRouting: vi.fn(), promoteNextProvider: vi.fn(), fitGraph: vi.fn(), rescanProjects: vi.fn(), syncContext: vi.fn(),
    toggleViewport: vi.fn(), viewport: '3d', projects: [{ id: 'finos-core', label: 'finos-core', origin: 'codex' }],
    switchProject: vi.fn(), goTo: [],
  });

  it('lists every required action and runs it', async () => {
    const a = actions();
    const onClose = vi.fn();
    render(<CommandPalette open onClose={onClose} actions={a} />);
    for (const label of [
      'Rescan Codex Projects', 'Sync Shared Context (AGENTS.md)', 'Dispatch New Task', 'Run Zero-Token Health Check',
      'Simulate Dry-Run Failover', 'Toggle Log Console', 'Promote Next Failover Provider', 'Toggle 3D / 2D Mode',
    ]) {
      expect(screen.getByText(new RegExp(label.replace(/[()]/g, '\\$&'), 'i'))).toBeTruthy();
    }
    fireEvent.click(screen.getByText('Rescan Codex Projects'));
    expect(a.rescanProjects).toHaveBeenCalled();
    expect(onClose).toHaveBeenCalled();
  });

  it('switches the active project from a searchable list', () => {
    const a = actions();
    render(<CommandPalette open onClose={vi.fn()} actions={a} />);
    fireEvent.click(screen.getByText('finos-core'));
    expect(a.switchProject).toHaveBeenCalledWith('finos-core');
  });
});

describe('multiplexed log console', () => {
  const events = [
    { id: 1, ts: '2026-12-19T12:00:00Z', event_type: 'task.completed', severity: 'info', message: 'claude finished t1', provider: 'claude', project_id: null, task_id: 't1', metadata: {} },
    { id: 2, ts: '2026-12-19T12:00:01Z', event_type: 'task.failover', severity: 'warning', message: 'codex hit quota', provider: 'codex', project_id: null, task_id: 't2', metadata: {} },
    { id: 3, ts: '2026-12-19T12:00:02Z', event_type: 'plan.submitted', severity: 'info', message: 'coordinator planned', provider: null, project_id: null, task_id: null, metadata: {} },
  ] as never[];

  it('filters by provider chip and search, and badges the stream mode honestly', () => {
    render(<LogDrawer events={events} mode="polling" open onToggle={vi.fn()} />);
    expect(screen.getByTestId('stream-mode').textContent).toMatch(/POLLING/);
    expect(screen.getAllByText(/\[CLAUDE\]|\[CODEX\]|\[COORDINATOR\]/).length).toBe(3);
    fireEvent.click(screen.getByRole('button', { name: 'codex' }));
    expect(screen.queryByText(/claude finished/)).toBeNull();
    expect(screen.getByText(/codex hit quota/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'coordinator' }));
    expect(screen.getByText(/coordinator planned/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'all' }));
    fireEvent.change(screen.getByLabelText(/Search logs/i), { target: { value: 'quota' } });
    expect(screen.queryByText(/claude finished/)).toBeNull();
    expect(screen.getByText(/codex hit quota/)).toBeTruthy();
  });
});
