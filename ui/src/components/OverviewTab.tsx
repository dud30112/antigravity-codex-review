import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { HeatmapDay, OverviewPayload } from '../types';
import { t, type Locale } from '../i18n';
import { IconFile, IconRefresh } from './Icons';

interface Props {
  locale: Locale;
  overview: OverviewPayload | null;
  loading: boolean;
  projectFilter: string;
  onProjectChange: (dir: string) => void;
  onRefresh: () => void;
  onSelectSession: (sessionId: string) => void;
  onOpenFile: (path: string) => void;
}

type OriginFilter = 'all' | 'agy' | 'direct';
type MetricMode = 'sessions' | 'tokens';

function fmtNum(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}

/** Pure local calendar YYYY-MM-DD formatting (zero UTC timezone shift). */
function toLocalIso(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function parseLocalDate(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

const MONTH_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export function OverviewTab({
  locale,
  overview,
  loading,
  projectFilter,
  onProjectChange,
  onRefresh,
  onSelectSession,
  onOpenFile,
}: Props) {
  const [origin, setOrigin] = useState<OriginFilter>('all');
  const [metric, setMetric] = useState<MetricMode>('sessions');
  const [hoverDay, setHoverDay] = useState<{ date: string; day: HeatmapDay | null } | null>(null);
  const [pinnedDay, setPinnedDay] = useState<{ date: string; day: HeatmapDay | null } | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);

  const getCellValue = (day: HeatmapDay | null): number => {
    if (!day) return 0;
    const directSessions = day.direct_sessions ?? Math.max(0, day.sessions - day.agy_sessions);
    const directTokens = day.direct_tokens ?? Math.max(0, day.tokens - day.agy_tokens);
    if (metric === 'sessions') {
      return origin === 'agy' ? day.agy_sessions : origin === 'direct' ? directSessions : day.sessions;
    }
    return origin === 'agy' ? day.agy_tokens : origin === 'direct' ? directTokens : day.tokens;
  };

  const { weeks, monthLabels } = useMemo(() => {
    const map = new Map<string, HeatmapDay>();
    for (const d of overview?.heatmap_days ?? []) {
      map.set(d.date, d);
    }
    const todayDate = overview?.today ? parseLocalDate(overview.today) : new Date();
    const todayIso = toLocalIso(todayDate);

    // End of current week (Saturday) -> back 51 full weeks = exact 52 columns
    const weekEnd = new Date(todayDate);
    weekEnd.setDate(todayDate.getDate() + (6 - todayDate.getDay()));
    const start = new Date(weekEnd);
    start.setDate(weekEnd.getDate() - (52 * 7 - 1));

    // Compute log-scaled peak so one extreme day doesn't wash out the whole year
    const nonZeroVals: number[] = [];
    for (const d of overview?.heatmap_days ?? []) {
      const v = getCellValue(d);
      if (v > 0) nonZeroVals.push(v);
    }
    nonZeroVals.sort((a, b) => a - b);
    const p90 = nonZeroVals.length > 0
      ? nonZeroVals[Math.min(nonZeroVals.length - 1, Math.floor(nonZeroVals.length * 0.9))]
      : 1;
    const scaleMax = Math.max(1, p90);

    const cols: Array<Array<{ date: string; day: HeatmapDay | null; level: number; future: boolean }>> = [];
    const labels: Array<{ col: number; text: string }> = [];
    let lastMonth = -1;

    const cur = new Date(start);
    for (let wi = 0; wi < 52; wi++) {
      const col: Array<{ date: string; day: HeatmapDay | null; level: number; future: boolean }> = [];
      for (let dow = 0; dow < 7; dow++) {
        const iso = toLocalIso(cur);
        if (dow === 0 && cur.getMonth() !== lastMonth) {
          lastMonth = cur.getMonth();
          labels.push({ col: wi, text: MONTH_SHORT[lastMonth] });
        }
        const future = iso > todayIso;
        const day = future ? null : (map.get(iso) ?? null);
        const val = future ? 0 : getCellValue(day);
        let level = 0;
        if (val > 0) {
          const ratio = Math.log1p(val) / Math.log1p(scaleMax);
          level = ratio >= 0.85 ? 4 : ratio >= 0.55 ? 3 : ratio >= 0.28 ? 2 : 1;
        }
        col.push({ date: iso, day, level, future });
        cur.setDate(cur.getDate() + 1);
      }
      cols.push(col);
    }
    return { weeks: cols, monthLabels: labels };
  }, [overview, origin, metric]);

  // Auto-scroll heatmap to the latest week on narrow screens
  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollLeft = scrollRef.current.scrollWidth;
    }
  }, [overview]);

  if (loading && !overview) {
    return (
      <div class="ov-empty">
        <div class="spinner" />
        <span>{t(locale, 'loadingOverview')}</span>
      </div>
    );
  }

  if (!overview) {
    return (
      <div class="ov-empty">
        <button type="button" class="btn-primary" onClick={onRefresh}>
          <IconRefresh /> {t(locale, 'refresh')}
        </button>
      </div>
    );
  }

  const { kpis, insights } = overview;
  const activeInspect = hoverDay ?? pinnedDay;
  const themeClass = origin === 'agy' ? 'hm-agy' : origin === 'direct' ? 'hm-direct' : 'hm-all';

  return (
    <div class="ov-root">
      <div class="ov-header">
        <div class="ov-title-group">
          <h2 class="ov-title">{t(locale, 'overviewTitle')}</h2>
          <span class="ov-sub">
            AGY {kpis.agy_sessions} · Direct {kpis.direct_sessions} · {kpis.agy_share_pct}%
          </span>
        </div>
        <div class="ov-controls">
          <select
            class="select-sm"
            aria-label={t(locale, 'allProjects')}
            value={projectFilter}
            onChange={(e) => onProjectChange((e.target as HTMLSelectElement).value)}
          >
            <option value="">{t(locale, 'allProjects')}</option>
            {overview.projects.map((p) => (
              <option key={p.project_dir} value={p.project_dir}>
                {p.project_name} ({p.session_count})
              </option>
            ))}
          </select>
          <button
            type="button"
            class="btn-icon"
            onClick={onRefresh}
            disabled={loading}
            aria-label={t(locale, 'refresh')}
            title={t(locale, 'refresh')}
          >
            <IconRefresh class={loading ? 'spin' : ''} />
          </button>
        </div>
      </div>

      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label">{t(locale, 'kpiSessions')}</div>
          <div class="kpi-val">{kpis.total_sessions}</div>
          <div class="kpi-foot">{kpis.active_sessions} {t(locale, 'running')}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">{t(locale, 'kpiAgyShare')}</div>
          <div class="kpi-val">{kpis.agy_share_pct}%</div>
          <div class="bar-track kpi-bar">
            <div class="bar-fill" style={{ width: `${Math.min(100, Math.max(2, kpis.agy_share_pct))}%` }} />
          </div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">{t(locale, 'kpiTokens')}</div>
          <div class="kpi-val">{fmtNum(kpis.total_tokens)}</div>
          <div class="kpi-foot">AGY {fmtNum(kpis.agy_tokens)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label">{t(locale, 'kpiStreak')}</div>
          <div class="kpi-val">{kpis.current_streak_days}d / {kpis.longest_streak_days}d</div>
          <div class="kpi-foot">{t(locale, 'kpiProjects')}: {kpis.total_projects}</div>
        </div>
      </div>

      <div class={`ov-card ${themeClass}`}>
        <div class="ov-card-head hm-toolbar">
          <div class="seg-tabs">
            {(['all', 'agy', 'direct'] as OriginFilter[]).map((o) => (
              <button
                key={o}
                type="button"
                class={`seg-tab ${origin === o ? 'active' : ''}`}
                onClick={() => setOrigin(o)}
              >
                {o === 'all' ? t(locale, 'originAll') : o === 'agy' ? t(locale, 'originAgy') : t(locale, 'originDirect')}
              </button>
            ))}
          </div>
          <div class="seg-tabs">
            <button
              type="button"
              class={`seg-tab ${metric === 'sessions' ? 'active' : ''}`}
              onClick={() => setMetric('sessions')}
            >
              {t(locale, 'metricSessions')}
            </button>
            <button
              type="button"
              class={`seg-tab ${metric === 'tokens' ? 'active' : ''}`}
              onClick={() => setMetric('tokens')}
            >
              {t(locale, 'metricTokens')}
            </button>
          </div>
        </div>

        <div class="hm-scroll" ref={scrollRef}>
          <svg
            class="hm-svg"
            viewBox={`0 0 ${24 + weeks.length * 13} ${18 + 7 * 13}`}
            role="img"
            aria-label="52-week activity heatmap"
          >
            {monthLabels.map((ml) => (
              <text key={`${ml.col}-${ml.text}`} x={24 + ml.col * 13} y={11} class="hm-axis">
                {ml.text}
              </text>
            ))}
            {[1, 3, 5].map((dow) => (
              <text key={dow} x={0} y={18 + dow * 13 + 8} class="hm-axis">
                {dow === 1 ? 'Mon' : dow === 3 ? 'Wed' : 'Fri'}
              </text>
            ))}
            {weeks.map((col, wi) =>
              col.map((cell, di) => (
                <rect
                  key={cell.date}
                  x={24 + wi * 13}
                  y={18 + di * 13}
                  width={10}
                  height={10}
                  rx={2.5}
                  class={`hm-cell ${cell.future ? 'hm-future' : `hm-l${cell.level}`} ${
                    pinnedDay?.date === cell.date ? 'hm-pinned' : ''
                  }`}
                  onMouseEnter={() => !cell.future && setHoverDay({ date: cell.date, day: cell.day })}
                  onMouseLeave={() => setHoverDay(null)}
                  onClick={() =>
                    !cell.future &&
                    setPinnedDay((prev) =>
                      prev?.date === cell.date ? null : { date: cell.date, day: cell.day }
                    )
                  }
                >
                  <title>
                    {cell.future
                      ? cell.date
                      : `${cell.date}: ${cell.day?.sessions ?? 0} sessions (AGY ${cell.day?.agy_sessions ?? 0}), ${fmtNum(cell.day?.tokens ?? 0)} tokens`}
                  </title>
                </rect>
              ))
            )}
          </svg>
        </div>

        <div class="hm-footer">
          <div class="hm-inspect">
            {activeInspect ? (
              <span>
                <strong class="mono">{activeInspect.date}</strong> ·{' '}
                {activeInspect.day?.sessions ?? 0} sessions (AGY {activeInspect.day?.agy_sessions ?? 0}) ·{' '}
                {fmtNum(activeInspect.day?.tokens ?? 0)} tok
              </span>
            ) : (
              <span class="muted">{overview.today}</span>
            )}
          </div>
          <div class="hm-legend">
            <span>{t(locale, 'heatmapLess')}</span>
            {[0, 1, 2, 3, 4].map((lv) => (
              <span key={lv} class={`hm-swatch hm-l${lv}`} />
            ))}
            <span>{t(locale, 'heatmapMore')}</span>
          </div>
        </div>
      </div>

      <div class="ov-two-col">
        <div class="ov-card">
          <div class="ov-card-head"><span>{t(locale, 'modelBreakdown')}</span></div>
          <div class="ov-list">
            {insights.model_breakdown.map((m) => (
              <div key={m.name} class="model-row">
                <div class="model-row-top">
                  <span class="mono">{m.name}</span>
                  <span class="muted tabular">{m.count} ({m.share_pct}%) · {fmtNum(m.tokens)}</span>
                </div>
                <div class="bar-track">
                  <div class="bar-fill" style={{ width: `${Math.max(4, m.share_pct)}%` }} />
                </div>
              </div>
            ))}
          </div>
        </div>

        <div class="ov-card">
          <div class="ov-card-head"><span>{t(locale, 'hotFiles')}</span></div>
          <div class="ov-list">
            {overview.hot_files.slice(0, 8).map((f) => (
              <button
                key={f.path}
                type="button"
                class="hot-file-row"
                onClick={() => onOpenFile(f.path)}
                title={f.path}
              >
                <IconFile />
                <span class="truncate">{f.short_name}</span>
                <span class="pill-count tabular">{f.session_count}</span>
              </button>
            ))}
          </div>
        </div>
      </div>

      <div class="ov-card">
        <div class="ov-card-head"><span>{t(locale, 'recentSessions')}</span></div>
        <div class="ov-list">
          {overview.recent_sessions.slice(0, 10).map((s) => (
            <button
              key={s.session_id}
              type="button"
              class="recent-row"
              onClick={() => onSelectSession(s.session_id)}
            >
              <span class={`dot dot-${s.status}`} />
              <span class="truncate recent-title">{s.title}</span>
              <span class="tag-subtle">{s.origin === 'agy' ? 'AGY' : 'Direct'}</span>
              <span class="muted mono tabular">{fmtNum(s.total_tokens)}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
