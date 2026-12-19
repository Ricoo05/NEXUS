/** Same-origin in the browser and Edge App Mode; the Tauri webview has its own origin so it talks to loopback. */
export const API_BASE: string =
  typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window ? 'http://127.0.0.1:8765' : '';

export type AuthHeadersProvider = () => Promise<Record<string, string>> | Record<string, string>;

export interface ApiAuthStatus {
  auth_required: boolean;
  authenticated: boolean;
}

let headersProvider: AuthHeadersProvider | null = null;
const authListeners = new Set<() => void>();

/** Register a cross-origin auth header provider (e.g. Tauri Rust IPC reading `%USERPROFILE%\.nexus\runtime\api_token`). */
export function setAuthHeadersProvider(provider: AuthHeadersProvider | null): void {
  headersProvider = provider;
}

/** Return extra request headers (empty in same-origin cookie mode; uses Tauri Rust IPC when inside the native shell). */
export async function getAuthHeaders(): Promise<Record<string, string>> {
  if (headersProvider) {
    try {
      const headers = await headersProvider();
      return headers && typeof headers === 'object' ? { ...headers } : {};
    } catch {
      return {};
    }
  }
  if (typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window) {
    try {
      const { invoke } = await import('@tauri-apps/api/core');
      const headerValue = await invoke<string | null>('get_api_token_header');
      if (typeof headerValue === 'string' && headerValue.startsWith('Bearer ')) {
        return { Authorization: headerValue };
      }
    } catch {
      return {};
    }
  }
  return {};
}

export function subscribeAuthRequired(listener: () => void): () => void {
  authListeners.add(listener);
  return () => {
    authListeners.delete(listener);
  };
}

export function notifyAuthRequired(): void {
  authListeners.forEach((listener) => {
    try {
      listener();
    } catch {
      // ignore listener errors
    }
  });
}

function mergeHeaders(base: Record<string, string>, extra?: HeadersInit): Record<string, string> | undefined {
  const out: Record<string, string> = { ...base };
  if (extra) {
    if (typeof Headers !== 'undefined' && extra instanceof Headers) {
      extra.forEach((v, k) => {
        out[k] = v;
      });
    } else if (Array.isArray(extra)) {
      for (const [k, v] of extra) out[k] = v;
    } else {
      Object.assign(out, extra);
    }
  }
  return Object.keys(out).length > 0 ? out : undefined;
}

export async function authFetch(
  pathOrUrl: string,
  init?: RequestInit & { skipAuthNotify?: boolean }
): Promise<Response> {
  const { skipAuthNotify, ...requestInit } = init ?? {};
  const url = pathOrUrl.startsWith('http') ? pathOrUrl : `${API_BASE}${pathOrUrl}`;
  const extraHeaders = await getAuthHeaders();
  const headers = mergeHeaders(extraHeaders, requestInit.headers);
  const res = await fetch(url, {
    ...requestInit,
    ...(headers ? { headers } : {}),
    credentials: requestInit.credentials ?? 'same-origin',
  });
  if (res.status === 401 && !skipAuthNotify) {
    notifyAuthRequired();
  }
  return res;
}

export async function fetchAuthStatus(): Promise<ApiAuthStatus> {
  try {
    const res = await authFetch('/api/auth/status', { skipAuthNotify: true });
    if (res.status === 404 || res.status === 405) {
      return { auth_required: false, authenticated: true };
    }
    if (!res.ok) {
      return { auth_required: false, authenticated: true };
    }
    const data = (await res.json()) as Partial<ApiAuthStatus>;
    const required = Boolean(data?.auth_required);
    return {
      auth_required: required,
      authenticated: required ? Boolean(data?.authenticated) : true,
    };
  } catch {
    return { auth_required: false, authenticated: true };
  }
}

export async function loginWithToken(token: string): Promise<{ ok: boolean; error?: string }> {
  const candidate = token.trim();
  if (!candidate) {
    return { ok: false, error: 'Paste your NEXUS API token.' };
  }
  try {
    const res = await authFetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token: candidate }),
      skipAuthNotify: true,
    });
    if (res.ok) return { ok: true };
    if (res.status === 401) {
      return { ok: false, error: 'Invalid API token. Check ~/.nexus/runtime/api_token and try again.' };
    }
    let detail = `Sign-in failed (HTTP ${res.status}).`;
    try {
      const err = (await res.json()) as { detail?: string; error?: string };
      detail = err.detail ?? err.error ?? detail;
    } catch {
      // ignore parse errors
    }
    return { ok: false, error: detail };
  } catch {
    return { ok: false, error: 'Unable to reach local NEXUS server.' };
  }
}

export async function logoutSession(): Promise<boolean> {
  try {
    const res = await authFetch('/api/auth/logout', { method: 'POST', skipAuthNotify: true });
    return res.ok;
  } catch {
    return false;
  }
}
