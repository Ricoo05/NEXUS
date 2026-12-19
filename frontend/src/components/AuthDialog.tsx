import { useEffect, useRef, useState } from 'react';
import { Eye, EyeOff, KeyRound } from 'lucide-react';
import { loginWithToken } from '../auth';

interface Props {
  open: boolean;
  onAuthenticated: () => void;
}

export function AuthDialog({ open, onAuthenticated }: Props) {
  const [tokenInput, setTokenInput] = useState('');
  const [showToken, setShowToken] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) {
      setError(null);
      setTokenInput('');
      setShowToken(false);
      const timer = window.setTimeout(() => inputRef.current?.focus(), 0);
      return () => window.clearTimeout(timer);
    }
  }, [open]);

  if (!open) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    const candidate = tokenInput;
    setTokenInput('');
    setShowToken(false);
    setError(null);
    setSubmitting(true);
    try {
      const res = await loginWithToken(candidate);
      if (res.ok) {
        onAuthenticated();
      } else {
        setError(res.error ?? 'Invalid API token.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 px-4 backdrop-blur-sm">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="nexus-auth-title"
        className="w-full max-w-md rounded-xl border border-nx-line2 bg-nx-panel p-5 shadow-2xl"
      >
        <div className="mb-3 flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg border border-nx-line2 bg-nx-raised text-zinc-200">
            <KeyRound className="h-4 w-4" />
          </div>
          <div>
            <h2 id="nexus-auth-title" className="text-[14px] font-semibold text-zinc-100">
              Sign in to NEXUS
            </h2>
            <p className="text-[11.5px] text-zinc-400">Local loopback session authentication required</p>
          </div>
        </div>

        <p className="mb-3 text-[12px] leading-relaxed text-zinc-300">
          Paste your NEXUS API token from{' '}
          <code className="rounded bg-nx-sunk px-1.5 py-0.5 font-mono text-[11px] text-zinc-200">
            ~/.nexus/runtime/api_token
          </code>{' '}
          (Windows:{' '}
          <code className="rounded bg-nx-sunk px-1.5 py-0.5 font-mono text-[11px] text-zinc-200">
            %USERPROFILE%\.nexus\runtime\api_token
          </code>
          ). Launching from the Desktop icon signs you in automatically.
        </p>

        <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
          <div className="relative">
            <input
              ref={inputRef}
              type={showToken ? 'text' : 'password'}
              value={tokenInput}
              onChange={(e) => setTokenInput(e.target.value)}
              placeholder="Paste your NEXUS API token"
              aria-label="NEXUS API token"
              autoComplete="off"
              spellCheck={false}
              className="w-full rounded-lg border border-nx-line2 bg-nx-sunk py-2 pl-3 pr-9 font-mono text-[12px] text-zinc-100 placeholder:text-zinc-500 focus:border-nx-line3 focus:outline-none"
            />
            <button
              type="button"
              onClick={() => setShowToken((v) => !v)}
              aria-label={showToken ? 'Hide API token' : 'Show API token'}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-zinc-400 hover:text-zinc-200"
            >
              {showToken ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
            </button>
          </div>

          {error && (
            <div
              role="alert"
              className="rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-[11.5px] text-red-200"
            >
              {error}
            </div>
          )}

          <div className="flex items-center justify-between gap-2 pt-1">
            <span className="text-[11px] text-zinc-400">Stored in HttpOnly session cookie only.</span>
            <button
              type="submit"
              disabled={submitting || !tokenInput.trim()}
              className="rounded-lg bg-zinc-100 px-3.5 py-1.5 text-[12px] font-medium text-zinc-950 transition-colors hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
            >
              {submitting ? 'Signing in…' : 'Sign in'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
