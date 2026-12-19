import { useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type { SessionDetail, TurnDetail } from './types';
import { mcpBridge } from './mcp';

function searchTerms(query: string, body: boolean) {
  const parts = (query.match(/(?:[^\s"]+|"[^"]*")+/g) || []).map(s => s.replaceAll('"','').toLowerCase());
  const files: string[] = [];
  const terms: string[] = [];
  for (const term of parts) {
    if (!term || /^(project|model|status|source|after|before|in):/.test(term)) continue;
    if (term.startsWith('file:')) files.push(term.slice(5).replaceAll('\\','/'));
    else if (body || parts.includes('in:body')) terms.push(term);
  }
  return { terms, files };
}

function hit(turn: TurnDetail, terms: string[], files: string[]) {
  if (files.length && turn.changed_files.some(f => files.some(term =>
    f.path.toLowerCase().replaceAll('\\','/').includes(term)))) return true;
  if (!terms.length) return false;
  const text = [turn.prompt, ...turn.assistant_messages.filter(m => m.phase !== 'commentary')
    .map(m => m.text)].join(' ').toLowerCase();
  return terms.some(term => text.includes(term));
}

function highlight(element: HTMLElement, terms: string[]) {
  // Leave the framework-managed Markdown intact. The round itself is highlighted on older webviews.
  if (!('highlights' in CSS) || !('Highlight' in globalThis)) return;
  const ranges: Range[] = [];
  const nodes = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  for (let node = nodes.nextNode(); node && ranges.length < 250; node = nodes.nextNode()) {
    const text = (node.textContent || '').toLowerCase();
    for (const term of terms) {
      if (!term) continue;
      let start = 0;
      while (ranges.length < 250 && (start = text.indexOf(term,start)) !== -1) {
        const end = start + term.length;
        if (end > (node.textContent || '').length) break;
        const range = new Range();
        range.setStart(node,start);
        range.setEnd(node,end);
        ranges.push(range);
        start = end;
      }
    }
  }
  CSS.highlights.set('review-match', new Highlight(...ranges));
  return () => CSS.highlights.delete('review-match');
}

export function useMatches(detail: SessionDetail | null, revision: string, query: string, body: boolean,
  target: number, zh: boolean, onError: (message: string) => void, fold: number) {
  const sid = detail?.summary.session_id;
  const first = detail?.turns[0]?.round_index || 0;
  const [older, setOlder] = useState<{turn: TurnDetail; sid: string; revision: string} | null>(null);
  const [current, setCurrent] = useState(0);
  const lastJump = useRef('');
  const {terms, files} = useMemo(() => searchTerms(query, body), [query, body]);
  const remote = !!sid && target > 0 && first > target && !!(terms.length || files.length);
  const extra = remote && older?.sid === sid && older.revision === revision &&
    older.turn.round_index === target ? older.turn : null;

  // A distant result needs one record, not every intervening page.
  useEffect(() => {
    if (!remote || !sid || extra) return;
    let active = true;
    void mcpBridge.callTool<{detail: SessionDetail | null; meta_ts: string}>('review_get_session_detail', {
      session_id: sid, lightweight:true, before_round:target+1, turn_limit:1,
    }).then(res => {
      const turn = res.detail?.turns[0];
      if (active && res.meta_ts === revision && turn?.round_index === target) setOlder({ turn, sid, revision });
    }).catch(err => { if (active) onError(String(err)); });
    return () => { active = false; };
  }, [sid, target, remote, extra, revision, onError]);
  const turns = useMemo(() => extra ? [extra,...(detail?.turns || [])] : detail?.turns || [], [extra,detail]);
  const hits = useMemo(() => !terms.length && !files.length ? [] : turns
    .filter(turn => turn.round_index === target || hit(turn,terms,files)).map(turn => turn.round_index),
  [turns,target,terms,files]);
  useEffect(() => {
    lastJump.current = '';
    setCurrent(target);
  }, [sid,query,body,target]);
  const index = hits.includes(current) ? hits.indexOf(current) : hits.length-1;
  const selected = hits[index];

  useEffect(() => {
    if (!selected || (remote && !extra)) return;
    const el = document.getElementById('round-' + selected);
    if (!el) return;
    el.classList.add('match-focus');
    const clear = highlight(el, [...terms,...files]);
    let frame = 0;
    const key = sid + ':' + selected;
    if (lastJump.current !== key) {
      frame = requestAnimationFrame(() => {
        if (el.isConnected) {
          el.scrollIntoView({ block:'center' });
          lastJump.current = key;
        }
      });
    }
    return () => { cancelAnimationFrame(frame); el.classList.remove('match-focus'); clear?.(); };
  }, [selected, remote, extra, sid, terms, files, turns, fold]);

  return {
    turns, extra, expandExtra: (turn: TurnDetail) => sid && setOlder({turn,sid,revision}),
    nav: hits.length ? <span class="match-nav">
      <button class="pill pill-xs" disabled={hits.length < 2}
        aria-label={zh ? '上一命中' : 'Previous match'}
        onClick={() => setCurrent(hits[(index+hits.length-1)%hits.length])}>↑</button>
      <small>{zh ? '命中' : 'Match'} {index+1}/{hits.length}</small>
      <button class="pill pill-xs" disabled={hits.length < 2}
        aria-label={zh ? '下一命中' : 'Next match'}
        onClick={() => setCurrent(hits[(index+1)%hits.length])}>↓</button>
    </span> : null,
  };
}
