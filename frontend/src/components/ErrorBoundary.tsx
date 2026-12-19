import { Component, type ErrorInfo, type ReactNode } from 'react';

interface Props {
  children: ReactNode;
}

interface State {
  error: Error | null;
}

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Keep error handling local and avoid leaking sensitive state externally.
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#0E0F12] p-6 text-zinc-100">
        <div className="w-full max-w-md rounded-xl border border-[#282B36] bg-[#16181E] p-6">
          <h1 className="text-base font-semibold text-zinc-100">NEXUS encountered a UI error</h1>
          <p className="mt-2 break-words font-mono text-xs text-red-300">{this.state.error.message}</p>
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-4 rounded-lg border border-[#323645] bg-[#1F232D] px-3 py-1.5 text-xs font-medium text-zinc-100 transition-colors hover:bg-[#282D39]"
          >
            Reload window
          </button>
        </div>
      </div>
    );
  }
}
