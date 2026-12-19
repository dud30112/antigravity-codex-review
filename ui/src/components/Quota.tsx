import {resolveLocale,t} from '../i18n';
import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import { QuotaPoller, quotaPeriod } from '../quotaPoller';
import { mcpBridge } from '../mcp';
import type { QuotaPayload, QuotaWindow, ReviewSettings } from '../types';

function readWindowPct(w?: QuotaWindow | null): number | null {
  if (!w) return null;
  if (typeof w.remaining_percent === 'number') return w.remaining_percent;
  if (typeof w.remaining_pct === 'number') return w.remaining_pct;
  if (typeof w.used_percent === 'number') return 100 - w.used_percent;
  if (typeof w.used_pct === 'number') return 100 - w.used_pct;
  return null;
}

export function Quota({ openSettings,count,initial, ready, running, finished, settings, empty }: {
  openSettings:()=>void; count:number; initial: QuotaPayload | null; ready: boolean; running: boolean; finished: number;
  settings: ReviewSettings | null; empty: string;
}) {
  const locale=resolveLocale(settings?.ui_locale);
  const [data, setData] = useState(initial);
  const [now,setNow] = useState(Date.now);
  const [open,setOpen] = useState(false);
  useEffect(()=>{
    if (!open) return;
    const timer=window.setInterval(()=>setNow(Date.now()),1000);
    return ()=>window.clearInterval(timer);
  },[open]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const dialog = useRef<HTMLDialogElement>(null);
  const lastFinish = useRef(finished);
  const firstRead = useRef(true);
  const poll: QuotaPoller = useMemo(() => new QuotaPoller(async force => {
    setBusy(true);
    try {
      const value = await mcpBridge.callTool<QuotaPayload>('review_get_quota', {force_refresh:force});
      setData(value);
      window.dispatchEvent(new Event('review-quota'));
      if (firstRead.current && value.codex?.source === 'recent_cache') {
        // Render the verified sample while the first live reading is fetched.
        void poll.refresh(true);
      }
      firstRead.current = false;
      const message = value.codex?.error || value.codex?.warning || value.error || '';
      setError(message);
      return !message && value.codex?.available !== false && !['rollout_cache','account_cache'].includes(value.codex?.source || '');
    } catch (err) { setError(String(err)); return false; }
    finally { setBusy(false); }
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
    poll.activity(running, finished !== lastFinish.current);
    lastFinish.current = finished;
  }, [running, finished, poll]);
  useEffect(() => { if (ready) poll.wake(); }, [initial, ready, poll]);
  const q = data ?? initial;
  const c = q?.codex;
  const windows = [c?.primary ?? q?.five_hour ?? q?.primary, c?.secondary ?? q?.seven_day ?? q?.secondary]
    .flatMap((w, index) => {
      const pct = readWindowPct(w);
      if (!w || pct === null) return [];
      const label = quotaPeriod(w.window_minutes, index === 0);
      const threshold = label === '7d' ? settings?.quota_warn_7d ?? 20 : settings?.quota_warn_5h ?? 20;
      return [{label, pct, low:pct <= threshold, reset:w.resets_at_local || w.reset_at || w.resets_in}];
    });
  const warning = error || c?.warning || c?.error;
  const historical = c?.source === 'rollout_cache' || c?.source === 'account_cache';
  const stale = historical || !!warning || c?.available === false;
  const sampled = Date.parse(c?.sampled_at || q?.fetched_at || '');
  const updated = Number.isFinite(sampled) ? new Date(sampled).toLocaleString() : '';
  const state = stale ? (windows.length ? t(locale,'pastSample') : t(locale,'failedRead'))
    : c?.source === 'recent_cache' ? t(locale,'cachedRead') : c?.source === 'app_server' ? t(locale,'liveRead') : t(locale,'waitingRead');
  return <>
    <button type="button" class="quota-pill tabular" title={[c?.plan_type, state, updated, warning].filter(Boolean).join(" · ")}
      onClick={() => { setNow(Date.now());setOpen(true);dialog.current?.showModal(); void poll.refresh(true); }}>
      {stale ? <span class="q-low">{state}</span> : c?.source === 'recent_cache' && <span>{t(locale,'cacheBadge')}</span>}
      {windows.length ? windows.map(w => <span class={w.low ? 'q-low' : ''}>{w.label} <strong>{Number(w.pct.toFixed(1))}%</strong></span>) : empty}
    </button>
    <dialog class="review-panel" ref={dialog} onClose={()=>setOpen(false)}>
      <header><strong>Codex · {c?.plan_type || q?.plan || t(locale,'quotaDetails')}</strong>
        <button class="btn-ghost" onClick={()=>dialog.current?.close()}>{t(locale,'close')}</button></header>
      <section>
        {windows.map(w => <article key={w.label}>{w.label} · {t(locale,'leftLabel')} {Number(w.pct.toFixed(1))}% {w.low && ' · '+t(locale,'lowLabel')}<progress class="quota-progress" aria-label={w.label} value={w.pct} max={100}/>{t(locale,'resetLabel')} {w.reset || t(locale,'unknownTime')}</article>)}
        <p>{t(locale,'filterRunning')} · {count}</p>
        <p>{state}{updated && ' · '+Math.max(0,Math.floor((now-sampled)/1000))+(locale.startsWith('zh')?' 秒前':'s ago')}{busy && ' · '+t(locale,'busyLabel')}{updated && ' · '+t(locale,'sampleLabel')+' '+updated}</p>
        <p>{t(locale,'quotaLimit')} · {stale?'—':windows.filter(w=>w.label==='5h'?settings?.quota_guardrail_enabled&&w.pct<=settings.quota_guardrail_threshold_pct:
          w.label==='7d'&&settings?.weekly_guardrail&&w.pct<=(settings.quota_guard_7d??15)).map(w=>w.label).join(' + ')||t(locale,'notTriggered')}</p>
        <button class="btn-ghost" onClick={()=>{dialog.current?.close();openSettings()}}>{t(locale,'settings')}</button>
        {warning && <p>{warning}</p>}
        <button class="btn-ghost" onClick={()=>void poll.refresh(true)}>{t(locale,'refreshQuota')}</button>
      </section>
    </dialog>
  </>;
}
