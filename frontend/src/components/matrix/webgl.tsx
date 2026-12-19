import { Component, type ErrorInfo, type ReactNode } from 'react';

/** True when a WebGL context can really be created (false in jsdom, headless CI and blocklisted GPUs). */
export function webglAvailable(): boolean {
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2') ?? canvas.getContext('webgl');
    if (!gl) return false;
    (gl as WebGLRenderingContext).getExtension('WEBGL_lose_context')?.loseContext();
    return true;
  } catch {
    return false;
  }
}

export function prefersReducedMotion(): boolean {
  try {
    return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  } catch {
    return false;
  }
}

interface BoundaryProps {
  children: ReactNode;
  onError: (reason: string) => void;
}

/** Catches render/shader errors from the 3D tree so the dashboard falls back to the 2D tactical view. */
export class WebGLBoundary extends Component<BoundaryProps, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: Error, _info: ErrorInfo) {
    this.props.onError(error.message || 'WebGL render error');
  }

  render() {
    return this.state.failed ? null : this.props.children;
  }
}

const KEY = 'nexus.viewport';

export function loadViewportPreference(): '3d' | '2d' | null {
  try {
    const v = window.localStorage.getItem(KEY);
    return v === '3d' || v === '2d' ? v : null;
  } catch {
    return null;
  }
}

export function saveViewportPreference(mode: '3d' | '2d'): void {
  try {
    window.localStorage.setItem(KEY, mode);
  } catch {
    // storage can be unavailable (private mode / webview); the toggle still works for this session
  }
}
