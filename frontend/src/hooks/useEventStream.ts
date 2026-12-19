import { useEffect, useRef, useState } from 'react';
import { API_BASE, api } from '../api';
import type { NexusEvent } from '../types';

export type StreamMode = 'connecting' | 'sse' | 'polling' | 'offline';

const POLL_MS = 3000;

/**
 * Live event stream: Server-Sent Events first; if the stream errors, fall back to polling
 * `/api/v1/events` and report the active mode so the UI can badge it honestly.
 */
export function useEventStream(
  onEvents: (updater: (prev: NexusEvent[]) => NexusEvent[]) => void,
  maxEvents: number
): StreamMode {
  const [mode, setMode] = useState<StreamMode>('connecting');
  const lastId = useRef(0);

  useEffect(() => {
    let es: EventSource | null = null;
    let timer: number | undefined;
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

    if (typeof EventSource === 'undefined') {
      startPolling();
    } else {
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
    }
    return () => {
      disposed = true;
      es?.close();
      if (timer !== undefined) window.clearInterval(timer);
    };
  }, [onEvents, maxEvents]);

  return mode;
}
