import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import type { SessionSummary } from './types';

export function busySession(summary?: SessionSummary) {
  return summary && (summary.status === 'running' || !!summary.active_run_id ||
    ['waiting','unknown','cancelling','stop_failed'].includes(summary.activity || ''));
}

export function useActivity(sessions: SessionSummary[], selected?: SessionSummary) {
  const [finished, setFinished] = useState(0);
  const [globalRunning, setGlobalRunning] = useState(0);
  const [notices, setNotices] = useState<string[]>([]);
  const activeIds = useRef(new Set<string>());
  const titles = useRef(new Map<string, string>());

  const completed = useCallback((ids: string[]) => {
    if (!ids.length) return;
    setFinished(n => n + 1);
    setNotices(old => [...new Set([...ids, ...old])].slice(0, 10));
  }, []);

  const syncActivity = useCallback((ids?: string[], rows?: SessionSummary[]) => {
    if (!ids) return;
    const next = new Set(ids);
    const previous = activeIds.current;
    for (const row of rows || []) {
      if (row.active_run_id && previous.delete(row.active_run_id)) previous.add(row.session_id);
      if (previous.has(row.session_id) && busySession(row)) next.add(row.session_id);
    }
    completed([...previous].filter(id => !next.has(id) && !id.startsWith('run-')));
    activeIds.current = next;
    setGlobalRunning(next.size);
  }, [completed]);

  useEffect(() => {
    const ended: string[] = [];
    const rows = selected && !sessions.some(s => s.session_id === selected.session_id) ?
      [...sessions, selected] : sessions;
    for (const row of rows) {
      const id = row.session_id;
      if (row.active_run_id || row.status === 'running') {
        activeIds.current.add(id);
        titles.current.set(id, row.title);
      } else if (!busySession(row) && activeIds.current.delete(id)) {
        titles.current.set(id, row.title);
        ended.push(id);
      }
    }
    completed(ended);
  }, [selected, sessions, completed]);

  const isSelectedRunning = !!busySession(selected);
  const hasAnyRunning = globalRunning > 0 || isSelectedRunning || sessions.some(busySession);
  return {
    finished, activeIds, globalRunning, syncActivity, isSelectedRunning, hasAnyRunning,
    notices, title: (id: string) => titles.current.get(id) || id,
    dismiss: (id: string) => setNotices(rows => rows.filter(item => item !== id)),
  };
}

// List refresh stays independent from slow detail and history requests.
export function useListPolling(running: boolean, refresh: (args: { silent: boolean }) => Promise<void>) {
  useEffect(() => {
    let stopped = false;
    let busy = false;
    let timer: number;
    const interval = running ? 5000 : 15000;
    const schedule = (delay: number) => {
      window.clearTimeout(timer);
      if (!stopped && !document.hidden) timer = window.setTimeout(tick, delay);
    };
    const tick = async () => {
      if (busy || stopped || document.hidden) return;
      busy = true;
      try { await refresh({ silent: true }); }
      finally { busy = false; schedule(interval); }
    };
    const resume = () => schedule(120);
    schedule(interval);
    document.addEventListener('visibilitychange', resume);
    window.addEventListener('focus', resume);
    return () => {
      stopped = true;
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', resume);
      window.removeEventListener('focus', resume);
    };
  }, [running, refresh]);
}
