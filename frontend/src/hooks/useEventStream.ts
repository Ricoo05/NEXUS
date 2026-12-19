import { useEffect, useRef, useState } from 'react';
import { API_BASE, api, getAuthHeaders } from '../api';
import { authFetch } from '../auth';
import type { NexusEvent } from '../types';

export type StreamMode = 'connecting' | 'sse' | 'polling' | 'offline';

const POLL_MS = 3000;

/**
 * Live event stream: Server-Sent Events first; if the stream errors, fall back to polling
 * `/api/v1/events` and report the active mode so the UI can badge it honestly.
 */
export function useEventStream(
  onEvents: (updater: (prev: NexusEvent[]) => NexusEvent[]) => void,
  maxEvents: number,
  enabled = true,
  authEpoch = 0
): StreamMode {
  const [mode, setMode] = useState<StreamMode>('connecting');
  const lastId = useRef(0);

  useEffect(() => {
    if (!enabled) return;
    let es: EventSource | null = null;
    let timer: number | undefined;
    let ac: AbortController | null = null;
    let disposed = false;

    const merge = (incoming: NexusEvent[]) => {
      if (incoming.length === 0) return;
      onEvents((prev) => {
        const seen = new Set(prev.map((e) => e.id));
        const fresh = incoming.filter((e) => !seen.has(e.id));
        return fresh.length ? [...prev, ...fresh].slice(-maxEvents) : prev;
      });
      lastId.current = Math.max(lastId.current, ...incoming.map((e) => e.id));
    };

    const startPolling = () => {
      if (timer !== undefined || disposed) return;
      const tick = async () => {
        try {
          const res = await api.getEvents(lastId.current);
          if (!disposed) {
            merge(res.events);
            setMode('polling');
          }
        } catch {
          if (!disposed) setMode('offline');
        }
      };
      void tick();
      timer = window.setInterval(() => void tick(), POLL_MS);
    };

    const startEventSource = () => {
      es = new EventSource(`${API_BASE}/api/v1/events/stream`);
      es.onopen = () => {
        if (timer !== undefined) {
          window.clearInterval(timer);
          timer = undefined;
        }
        setMode('sse');
      };
      es.onerror = () => startPolling();
      es.addEventListener('nexus', (evt) => {
        try {
          merge([JSON.parse((evt as MessageEvent).data) as NexusEvent]);
        } catch {
          // ignore malformed event payload
        }
      });
    };

    const startFetchSse = async () => {
      ac = new AbortController();
      try {
        const res = await authFetch('/api/v1/events/stream', {
          headers: { Accept: 'text/event-stream' },
          signal: ac.signal,
        });
        if (!res.ok || !res.body) {
          startPolling();
          return;
        }
        setMode('sse');
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        while (!disposed) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const frames = buffer.split(/\r?\n\r?\n/);
          buffer = frames.pop() ?? '';
          for (const frame of frames) {
            const dataLines = frame
              .split(/\r?\n/)
              .filter((line) => line.startsWith('data:'))
              .map((line) => line.slice(5).trim());
            if (!dataLines.length) continue;
            try {
              merge([JSON.parse(dataLines.join('\n')) as NexusEvent]);
            } catch {
              // ignore malformed event payload
            }
          }
        }
      } catch {
        if (!disposed) startPolling();
      }
    };

    if (!API_BASE) {
      if (typeof EventSource === 'undefined') startPolling();
      else startEventSource();
    } else {
      void getAuthHeaders().then((hdrs) => {
        if (disposed) return;
        if (hdrs.Authorization || hdrs.authorization) {
          void startFetchSse();
        } else if (typeof EventSource === 'undefined') {
          startPolling();
        } else {
          startEventSource();
        }
      });
    }

    return () => {
      disposed = true;
      es?.close();
      ac?.abort();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [onEvents, maxEvents, enabled, authEpoch]);

  return mode;
}
