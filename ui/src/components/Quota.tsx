import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { QuotaPoller, quotaPeriod } from '../quotaPoller';
import { mcpBridge } from '../mcp';
import type { QuotaPayload, QuotaWindow, ReviewSettings } from '../types';

function readWindowPct(w?: QuotaWindow | null): number | null {
  if (!w) return null;
  if (typeof w.remaining_percent === 'number') return Math.round(w.remaining_percent);
  if (typeof w.remaining_pct === 'number') return Math.round(w.remaining_pct);
  if (typeof w.used_percent === 'number') return Math.round(100 - w.used_percent);
  if (typeof w.used_pct === 'number') return Math.round(100 - w.used_pct);
  return null;
}

export function Quota({ initial, ready, running, settings, empty }: {
  initial: QuotaPayload | null; ready: boolean; running: boolean;
  settings: ReviewSettings | null; empty: string;
}) {
  const [data, setData] = useState(initial);
  const [updated, setUpdated] = useState('');
  const [error, setError] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const wasRunning = useRef(false);
  const poll = useMemo(() => new QuotaPoller(async () => {
    try {
      const value = await mcpBridge.callTool<QuotaPayload>('review_get_quota', {force_refresh:true});
      setData(value);
      setUpdated(new Date().toLocaleTimeString());
      setError(value.codex?.error || value.error || '');
    } catch (err) { setError(String(err)); }
  }), []);
  useEffect(() => {
    if (!ready) return;
    const visible = () => poll.setVisible(!document.hidden);
    const wake = () => { if (!document.hidden) poll.wake(); };
    visible();
    document.addEventListener('visibilitychange', visible);
    window.addEventListener('focus', wake);
    return () => {
      poll.setVisible(false);
      document.removeEventListener('visibilitychange', visible);
      window.removeEventListener('focus', wake);
    };
  }, [ready, poll]);
  useEffect(() => {
    poll.activity(running, wasRunning.current && !running);
    wasRunning.current = running;
  }, [running, poll]);
  useEffect(() => { if (ready) poll.wake(); }, [initial, ready, poll]);
  const q = data ?? initial;
  const c = q?.codex;
  const windows = [c?.primary ?? q?.five_hour ?? q?.primary, c?.secondary ?? q?.seven_day ?? q?.secondary]
    .flatMap((w, index) => {
      const pct = readWindowPct(w);
      if (!w || pct === null) return [];
      const label = quotaPeriod(w.window_minutes, index === 0);
      const threshold = label === '7d' ? settings?.quota_warn_7d ?? 15 : settings?.quota_warn_5h ?? 20;
      return [{label, pct, low:pct <= threshold, reset:w.resets_at_local || w.reset_at || w.resets_in}];
    });
  const stale = !!error || c?.source === 'rollout_cache';
  return <>
    <button type="button" class="quota-pill tabular" title="点击刷新 · 查看额度详情"
      onClick={() => { dialog.current?.showModal(); void poll.refresh(); }}>
      {stale && <span class="q-low">!</span>}
      {windows.length ? windows.map(w => <span class={w.low ? 'q-low' : ''}>{w.label} <strong>{w.pct}%</strong></span>) : empty}
    </button>
    <dialog class="review-panel" ref={dialog}>
      <header><strong>Codex · {c?.plan_type || q?.plan || '额度详情'}</strong>
        <button class="btn-ghost" onClick={()=>dialog.current?.close()}>关闭</button></header>
      <section>
        {windows.map(w => <article>{w.label} · 剩余 {w.pct}% {w.low && ' · 额度偏低'}<br/>重置时间　{w.reset || '未知'}</article>)}
        <p>{stale ? '历史数据或刷新失败' : updated ? '实时查询' : '正在查询'}　{updated}</p>
        {error && <p>{error}</p>}
        <button class="btn-ghost" onClick={()=>void poll.refresh()}>刷新额度</button>
      </section>
    </dialog>
  </>;
}
