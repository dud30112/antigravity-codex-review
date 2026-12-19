import { projectKey, type projectPrefs } from '../projects';
import { useState } from 'preact/hooks';
import { activity, sessionSource, orderSessions, readSet, saveSet } from '../sessionView';
import type { SessionSummary } from '../types';
import type { Locale } from '../i18n';

import { fmtRelTime, fmtTokens } from '../format';

export function SessionList({ prefs, sessions, pinned, order, selectedId, locale, select }: {
  prefs: ReturnType<typeof projectPrefs>; sessions: SessionSummary[]; pinned: Set<string>; order: string;
  selectedId: string | null; locale: Locale; select: (id: string) => void;
}) {
  const [folded,setFolded] = useState(()=>readSet('folded'));
  const groups = new Map<string, SessionSummary[]>();
  for (const item of orderSessions(sessions,pinned,order)) {
    const key = order === 'project' ? projectKey(item.project_dir) || (locale.startsWith('zh')?'未关联项目':'Unassigned') : '';
    if (!groups.has(key)) groups.set(key,[]);
    groups.get(key)!.push(item);
  }
  const toggle = (key: string) => {
    const next = new Set(folded);
    if (next.has(key)) next.delete(key); else next.add(key);
    setFolded(next);
    saveSet('folded', next);
  };
  return <>{Array.from(groups, ([dir, items]) =>
    <div key={dir}>
      {dir && <button class="project-fold truncate" title={items[0].project_dir || dir} aria-expanded={!folded.has(dir)} onClick={()=>toggle(dir)}>
        {folded.has(dir) ? '▸' : '▾'} {prefs[dir]?.alias || items[0].project_name || dir} · {items.length}
        {items[0].project_dir && <small class="truncate project-path" dir="auto">{items[0].project_dir}</small>}
      </button>}
      {(!dir || !folded.has(dir)) && items.map(s =>
                  <button
                    key={s.session_id}
                    type="button"
                    class={`session-row ${selectedId === s.session_id ? 'selected' : ''}`}
                    onClick={() => select(s.session_id)}
                  >
                    <div class="sc-row1">
                      <span class={`dot dot-${s.status}`} />
                      <span class="sc-title truncate">{pinned.has(s.session_id) && '★ '}{s.title}</span>
                    </div>
                    <div class="sc-row2">
                      <span class="truncate">{activity(s,Date.now(),locale)} · {prefs[projectKey(s.project_dir)]?.alias || s.project_name}</span>
                      <span class="tabular">{fmtRelTime(s.updated_at, locale)}</span>
                    </div>
                    <div class="sc-row3">
                      <span class="meta-chip truncate">{sessionSource(s)}</span>
                      {s.match_round && <span class="match-hit">{locale.startsWith("zh")?"第 "+s.match_round+" 轮":"#"+s.match_round}</span>}
                      {s.isolation_mode && (
                        <span class={`mode-tag mode-${s.isolation_mode}`}>{s.isolation_mode}</span>
                      )}
                      {s.changed_file_count > 0 && (
                        <span class="meta-chip tabular">{s.changed_file_count} {locale.startsWith("zh")?"文件":"files"}</span>
                      )}
                      {s.total_tokens > 0 && (
                        <span class="meta-chip mono tabular">{fmtTokens(s.total_tokens)}</span>
                      )}
                    </div>
                  </button>
      )}
    </div>
  )}</>;
}
