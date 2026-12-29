import { RouteHint } from './components/RouteHint';
import { projectKey, projectPrefs, rememberProject } from './projects';
import { draft, clearDrafts, migrateDrafts, needsReview } from './drafts';
import { useMatches } from './useMatches';
import { DraftNotice, forgetConflict, useDraft } from './useDraft';
import { useActivity, useListPolling } from './useActivity';
import { requestId, dispatch, dispatchError } from './dispatch';
import { NewSessionDialog, type NewTask } from './components/NewSessionDialog';
import { DeleteSessionDialog } from './components/DeleteSessionDialog';
import { WorkspaceReminder } from './components/WorkspaceReminder';
import './review36.css';
import { effortLabel, effortsFor } from './components/ModelPicker';
import { Quota } from './components/Quota';
import { SessionList } from './components/SessionList';
import { activity, sessionSource, clipText, readSet, saveSet } from './sessionView';
import { showOrganization } from './organization';
import { useCallback, useEffect, useMemo, useRef, useState } from 'preact/hooks';
import type {
  BootstrapPayload,
  CleanupPayload,
  DoctorReport,
  IsolationMode,
  OpenToolResult,
  OverviewPayload,
  ProjectEntry,
  QuotaPayload,

  ReviewSettings,
  SessionDelta,
  SessionDetail,
  SessionSummary,
  TurnDetail,
  WorktreeDiffPayload,
} from './types';
import { resolveLocale, t, type Locale } from './i18n';
import { mcpBridge } from './mcp';
import { TurnView } from './components/TurnView';
import { ProfileNotice } from './components/ProfileNotice';
import { OverviewTab } from './components/OverviewTab';
import { DiffModal } from './components/DiffModal';
import { CleanupModal, DoctorModal, SettingsModal } from './components/SettingsModal';
import { ConfirmModal } from './components/ConfirmModal';
import {
  IconArchive,
  IconChart,
  IconClose,
  IconDiff,
  IconDoctor,
  IconFolder,
  IconGlobe,
  IconMenu,
  IconPlus,
  IconRefresh,
  IconSearch,
  IconSend,
  IconSettings,
  IconSpark,
  IconStop,
  IconTrash,
} from './components/Icons';

import { fmtRelTime, fmtTokens } from './format';

function ResultSummary({detail,copy,locale}:{locale:Locale;detail:SessionDetail;copy:(text:string)=>void}) {
  const turn = [...detail.turns].reverse().find(t => !t.compacted || t.assistant_messages.length || t.error_reason);
  if (!turn || detail.summary.status === 'running') return null;
  const result = turn.error_reason || turn.assistant_messages.filter(m=>m.phase !== 'commentary').map(m=>m.text).join('\n');
  if (!result) return null;
  return <details class="result-summary" key={detail.summary.session_id}>
    <summary>{t(locale,'lastResult')} · {turn.changed_file_count} {t(locale,'filesUnit')} · {turn.command_count} {t(locale,'cmdUnit')}</summary>
    <p>{clipText(result,240)}</p>
    {!turn.preview_only && <button class="btn-ghost btn-xs" onClick={()=>copy(result)}>{t(locale,'copyFull')}</button>}
  </details>;
}

const PAGE = 12;
function mergeDelta(prev: SessionDetail, delta: SessionDelta): SessionDetail {
  const turns = delta.reset ? [...delta.updated_turns] : [...prev.turns];
  if (!delta.reset) {
    for (const ut of delta.updated_turns) {
      const idx = turns.findIndex((x) => x.turn_id === ut.turn_id || x.round_index === ut.round_index);
      if (idx >= 0) turns[idx] = ut;
      else turns.push(ut);
    }
    turns.sort((a, b) => a.round_index - b.round_index);
  }
  return {
    ...prev,
    rollout_path: delta.rollout_path,
    path_source: delta.path_source,
    candidate_count: delta.candidate_count,
    summary: delta.summary ?? prev.summary,
    turns,
    cursor: delta.cursor,
    file_size: delta.file_size,
    total_commands: delta.total_commands,
    total_changed_files: delta.total_changed_files,
    all_changed_files: delta.all_changed_files,
  };
}

function dedupeSessions(list: SessionSummary[]): SessionSummary[] {
  const seen = new Set<string>();
  const out: SessionSummary[] = [];
  for (const s of list) {
    if (!seen.has(s.session_id)) {
      seen.add(s.session_id);
      out.push(s);
    }
  }
  return out;
}

export function App() {
  const [tab, setTab] = useState<'review' | 'overview'>('review');
  const [drawerOpen, setDrawerOpen] = useState(false);

  // Core data
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [projects, setProjects] = useState<ProjectEntry[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [archivedCount, setArchivedCount] = useState(0);
  const [settings, setSettings] = useState<ReviewSettings | null>(null);
  const [quota, setQuota] = useState<QuotaPayload | null>(null);
  const [ready, setReady] = useState(false);
  const [pinned, setPinned] = useState(() => readSet('pins'));
  const [preferred, setPreferred] = useState('');
  const [order, setOrder] = useState('project');
  const listSeq = useRef(0);
  const loadedCount = useRef(25);
  const listBusy = useRef(false);
  const [listError, setListError] = useState(false);
  const [detailError, setDetailError] = useState(false);
  const [panel] = useState(requestId);

  // Filters
  const [query, setQuery] = useState('');
  const [filterMode, setFilterMode] = useState<'all' | 'running' | 'awaiting_confirmation' | 'archived' | 'completed' | 'aborted' | 'failed'>('all');
  const [prefs,setPrefs]=useState(projectPrefs);
  const [source,setSource]=useState('');
  const [bodySearch,setBodySearch]=useState(false);
  const [targetRound,setTargetRound]=useState(0);
  const [aliasInput,setAliasInput]=useState<string|null>(null);
  const [projectFilter, setProjectFilter] = useState('');
  const [loadingList, setLoadingList] = useState(false);

  // Selected session detail with race-protection refs
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selectedIdRef = useRef<string | null>(null);
  const detailReqSeqRef = useRef(0);
  const [detail, setDetail] = useState<SessionDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const metaTsRef = useRef<string>('');
  const pageSize = useRef(PAGE);
  const [paging, setPaging] = useState(false);
  const [lastSync, setLastSync] = useState('');
  const cursorRef = useRef<number>(0);
  const record = useDraft(selectedId || '');
  const pending = useDraft(selectedId || '', true);
  const prompt = record.data.text;
  const pendingText = pending.data.text;
  const reviewNeeded = needsReview(record.data, metaTsRef.current);
  const selectedMode = detail?.summary.isolation_mode || 'read-only';
  const [access, setAccess] = useState<{mode:IsolationMode;dir:string} | null>(null);
  const [writeConfirm, setWriteConfirm] = useState<string | null>(null);
  const [busyWorkspace, setBusyWorkspace] = useState('');
  const executionDir = detail?.summary.worktree_path || detail?.summary.execution_dir || detail?.summary.project_dir || '';
  const requestedMode = access?.dir === executionDir ? access.mode : null;
  const mode = selectedMode === 'worktree' ? selectedMode : requestedMode || selectedMode;
  const { finished, activeIds, globalRunning, syncActivity, isSelectedRunning, hasAnyRunning,
    notices, title: noticeTitle, dismiss } = useActivity(sessions, detail?.summary);
  const needsSnapshot=useRef(true);
  const loadingRef=useRef(false);
  const sendingRef=useRef(false);
  const restoreComposer=useCallback(()=>{
    setSelectedModel('@last');
    setSelectedEffort('@last');
    setWebSearch(false);
    setAccess(null);
    setBusyWorkspace('');
    setWriteConfirm(null);
    setUnread(false);
  },[]);
  const hostInitReceivedRef = useRef(false);
  const userSelectedRef = useRef(false);

  // Composer state
  const [selectedModel, setSelectedModel] = useState('@last');
  const [simple,setSimple]=useState(false);
  const [foldEpoch,setFoldEpoch]=useState(0);
  const [unread,setUnread]=useState(false);
  const positions=useRef(new Map<string,{top:number;size:number}>());
  const [selectedEffort, setSelectedEffort] = useState('@last');
  const [webSearch, setWebSearch] = useState(false);
  const [sending, setSending] = useState(false);

  // Overview (strictly lazy-loaded)
  const [overview, setOverview] = useState<OverviewPayload | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [overviewProject, setOverviewProject] = useState('');

  // Modals
  const [showSettings, setShowSettings] = useState(false);
  const [showDoctor, setShowDoctor] = useState(false);
  const [doctorReport, setDoctorReport] = useState<DoctorReport | null>(null);
  const [doctorLoading, setDoctorLoading] = useState(false);
  const [showDiff, setShowDiff] = useState(false);
  const [diffData, setDiffData] = useState<WorktreeDiffPayload | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [showCleanup, setShowCleanup] = useState(false);
  const [cleanupData, setCleanupData] = useState<CleanupPayload | null>(null);
  const [cleanupLoading, setCleanupLoading] = useState(false);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const [newTask,setNewTask] = useState<NewTask | null>(null);
  function openNew() {
    setNewTask({workspace:projectFilter || detail?.summary.project_dir || preferred});
  }

  const [showNewProject, setShowNewProject] = useState(false);
  const [newProjectPath, setNewProjectPath] = useState('');

  // Toast
  const [toast, setToast] = useState<string | null>(null);
  const toastTimer = useRef<number | null>(null);
  const showToast = useCallback((msg: string) => {
    setToast(msg);
    if (toastTimer.current) window.clearTimeout(toastTimer.current);
    toastTimer.current = window.setTimeout(() => setToast(null), 2400);
  }, []);

  const locale = resolveLocale(settings?.ui_locale);
  const zh = locale.startsWith('zh');
  const matches = useMatches(detail, metaTsRef.current, query, bodySearch, targetRound, zh, showToast, foldEpoch);
  const draftContext = () => ({
    revision: metaTsRef.current, round: detail?.summary.round_count, savedAt: Date.now(),
  });
  const newRounds = Math.max(0, (detail?.summary.round_count || 0) - (record.data.round ?? Infinity));

  const copyText = useCallback(
    async (text: string) => {
      try {
        if (!navigator.clipboard?.writeText) throw new Error('unavailable');
        await navigator.clipboard.writeText(text);
        showToast(t(locale, 'copiedToast'));
      } catch {
        showToast(t(locale, 'copyFailedToast'));
      }
    },
    [locale, showToast]
  );

  // Migrate temporary run_id -> canonical session_id seamlessly (fixes M3)
  const migrateSessionId = useCallback((oldId: string, newId: string) => {
    if (!oldId || !newId || oldId === newId) return;
    if (activeIds.current.delete(oldId)) activeIds.current.add(newId);
    setPinned(prev => {
      if (!prev.has(oldId)) return prev;
      const ids = new Set(prev);
      ids.delete(oldId);
      ids.add(newId);
      saveSet('pins', ids);
      return ids;
    });
    migrateDrafts(oldId, newId);
    if (selectedIdRef.current === oldId) {
      selectedIdRef.current = newId;
      setSelectedId(newId);
    }
    setSessions((prev) =>
      dedupeSessions(prev.map((s) => (s.session_id === oldId ? { ...s, session_id: newId } : s)))
    );
  }, []);

  const applyBootstrapPayload = useCallback((p: BootstrapPayload) => {
    loadedCount.current = Math.max(25, p.sessions?.length || 0);
    listSeq.current++;
    listBusy.current = false;
    setLoadingList(false);
    setListError(false);
    setSessions(dedupeSessions(p.sessions ?? []));
    setProjects(p.projects ?? []);
    setHasMore(Boolean(p.has_more));
    syncActivity(p.running_ids, p.sessions);
    setArchivedCount(p.archived_count ?? 0);
    if (p.settings) setSettings(p.settings);
    setQuota(p.quota ?? null);
    setReady(true);
  }, []);

  const loadSessions = useCallback(
    async (opts?: {
      q?: string;
      archived?: boolean;
      status?: string;
      projectDir?: string;
      offset?: number;
      append?: boolean;
      silent?: boolean;
    }) => {
      if (opts?.silent && listBusy.current) return;
      listBusy.current = true;
      const seq = ++listSeq.current;
      if (!opts?.silent) setLoadingList(true);
      try {
        const term=opts?.q ?? query;
        const q=[source && 'source:'+source,bodySearch && term.trim() && 'in:body',term].filter(Boolean).join(' ');
        const arch = opts?.archived ?? filterMode === 'archived';
        const status = opts?.status ?? (filterMode === 'all' || filterMode === 'archived' ? '' : filterMode);
        const proj = opts?.projectDir ?? projectFilter;
        const offset = opts?.offset ?? 0;
        const target = opts?.silent ? loadedCount.current : 25;
        const rows: SessionSummary[] = [];
        let res: BootstrapPayload;
        let pins: SessionSummary[] = [];
        do {
          res = await mcpBridge.callTool<BootstrapPayload>('review_list_sessions', {
            query: q, query_token: panel + ':' + seq, limit: Math.min(200, target - rows.length), offset: offset + rows.length,
            archived: arch, project_dir: proj, status,
            pinned_ids: !offset && !rows.length ? Array.from(pinned) : [],
          });
          if (seq !== listSeq.current) return;
          if (!rows.length) pins = res.pinned_sessions ?? [];
          rows.push(...res.sessions);
        } while (res.has_more && res.sessions.length && rows.length < target);
        loadedCount.current = Math.max(25, offset + rows.length);
        setSessions(prev => dedupeSessions([...(opts?.append ? prev : []), ...rows, ...pins]));
        if (!arch && res.projects) setProjects(res.projects);
        setHasMore(Boolean(res.has_more));
        syncActivity(res.running_ids, res.sessions);
        setArchivedCount(res.archived_count ?? 0);
        setListError(false);
      } catch (err) {
        if (seq !== listSeq.current) return;
        if (!opts?.silent) showToast(String(err));
        setListError(true);
      } finally {
        if (seq === listSeq.current) { listBusy.current = false; setLoadingList(false); }
      }
    },
    [source,bodySearch,query, filterMode, projectFilter, showToast, pinned]
  );

  const loadDetail = useCallback(
    async (sid: string, silent = false, rebuild = false) => {
      if (selectedIdRef.current !== sid) return;
      const reqSeq = ++detailReqSeqRef.current;
      loadingRef.current=true;
      needsSnapshot.current=true;
      if (!silent) {
        pageSize.current = positions.current.get(sid)?.size || PAGE;
        setLoadingDetail(true);
      }
      try {
        const res = await mcpBridge.callTool<{
          found: boolean;
          meta_ts: string;
          detail: SessionDetail | null;
        }>('review_get_session_detail', { session_id: sid, rebuild, lightweight:true, turn_limit: pageSize.current });

        // Guard against stale async response after user switched session (fixes C3)
        if (reqSeq !== detailReqSeqRef.current) return;
        if (selectedIdRef.current !== sid && selectedIdRef.current !== res.detail?.summary.session_id) {
          return;
        }

        if (res.found && res.detail) {
          const canonical = res.detail.summary.session_id;
          if (canonical && canonical !== sid) {
            migrateSessionId(sid, canonical);
          }
          needsSnapshot.current=false;
          if (!silent && res.detail.summary.project_dir) setPrefs(rememberProject(res.detail.summary.project_dir));
          setDetail(res.detail);
          setLastSync(new Date().toLocaleTimeString());
          setSessions(rows => rows.map(row => row.session_id === canonical ?
            {...res.detail!.summary, match_round: row.match_round} : row));
          if (!silent && (positions.current.has(sid) || res.detail.summary.round_count > PAGE)) requestAnimationFrame(() => {
            const box = document.querySelector('.turns-scroll');
            if (box && selectedIdRef.current === canonical) box.scrollTop = positions.current.get(sid)?.top ?? box.scrollHeight;
          });
          metaTsRef.current = res.meta_ts || '';
          cursorRef.current = res.detail.cursor || 0;
          setDetailError(false);
        } else setDetailError(true);
      } catch (err) {
        if (reqSeq !== detailReqSeqRef.current) return;
        if (!silent) showToast(String(err));
        setDetailError(true);
      } finally {
        if (reqSeq === detailReqSeqRef.current) { loadingRef.current=false; setLoadingDetail(false); }
      }
    },
    [migrateSessionId, showToast]
  );

  const expandTurn = async (turn: TurnDetail) => {
    const id=selectedIdRef.current, revision=metaTsRef.current;
    let text='', offset=0;
    do {
      const res: {part:string;next:number}=await mcpBridge.callTool('review_read_turn',{
        session_id:id,number:turn.round_index,turn_id:turn.turn_id,revision,offset
      });
      if (selectedIdRef.current!==id || metaTsRef.current!==revision) throw new Error(t(locale,'newer'));
      text+=res.part;
      offset=res.next;
    } while(offset);
    const expanded:TurnDetail=JSON.parse(text);
    if (turn === matches.extra) { matches.expandExtra(expanded); return expanded; }
    setDetail(prev=>prev && prev.summary.session_id===id ?
      {...prev,turns:prev.turns.map(item=>item===turn?expanded:item)} : prev);
    return expanded;
  };

  const loadEarlier = async () => {
    const id = selectedIdRef.current;
    const before = detail?.turns[0]?.round_index;
    if (!id || !before || paging) return;
    const seq = detailReqSeqRef.current;
    setPaging(true);
    try {
      const res = await mcpBridge.callTool<{detail: SessionDetail | null; meta_ts: string}>(
        'review_get_session_detail', {session_id: id, lightweight:true, turn_limit: PAGE, before_round: before}
      );
      if (id !== selectedIdRef.current || seq !== detailReqSeqRef.current) return;
      if (!res.detail || res.meta_ts !== metaTsRef.current) {
        void loadDetail(id, true);
        return;
      }
      const older = res.detail.turns;
      pageSize.current += older.length;
      const box = document.querySelector('.turns-scroll');
      const height = box?.scrollHeight || 0;
      const top = box?.scrollTop || 0;
      setDetail(prev => prev && prev.turns[0]?.round_index === before
        ? {...prev, turns: [...older, ...prev.turns]} : prev);
      requestAnimationFrame(() => {
        if (box && id === selectedIdRef.current) box.scrollTop = top + box.scrollHeight - height;
      });
    } catch (err) { showToast(String(err)); }
    finally { setPaging(false); }
  };

  const selectSession = useCallback(
    (sid: string, fromUser = true, matchRound = 0) => {
      setTargetRound(matchRound);
      if (fromUser) userSelectedRef.current = true;
      selectedIdRef.current = sid;
      setSelectedId(sid);
      restoreComposer();
      // Reset old detail/cursor/diff immediately so stale data can never be operated on (fixes C3)
      setDetail(null);
      setDiffData(null);
      cursorRef.current = 0;
      metaTsRef.current = '';
      setTab('review');
      setDrawerOpen(false);
      void loadDetail(sid);
    },
    [loadDetail, restoreComposer]
  );

  function closeSelection() {
    detailReqSeqRef.current++;
    selectedIdRef.current = null;
    setSelectedId(null);
    loadingRef.current = false;
    needsSnapshot.current = true;
    setDetail(null); setDiffData(null);
    setLoadingDetail(false); setDetailError(false);
    setWriteConfirm(null);
  }
  function changeProject(dir: string) {
    if (dir && (!detail || projectKey(dir) !== projectKey(detail.summary.project_dir))) {
      closeSelection();
    }
    setProjectFilter(dir);
  }
  function locate(id: string) {
    setProjectFilter(''); setFilterMode('all'); setQuery(''); setSource('');
    setBodySearch(false);
    selectSession(id);
    dismiss(id);
  }

  // Connect to Antigravity MCP App host once (0-RTT first paint with race guard!)
  useEffect(() => {
    let mounted = true;

    const handleOpenResult = (sc: OpenToolResult) => {
      if (!mounted) return;
      hostInitReceivedRef.current = true;
      setPreferred(sc.preferred_workspace || '');
      if (sc.preferred_workspace) {
        setProjectFilter(sc.preferred_workspace);
        setFilterMode('all');
        setQuery(sc.initial_query || '');
        userSelectedRef.current = false;
      }
      if (sc.initial_query) setQuery(sc.initial_query);
      if (sc.initial_payload) {
        applyBootstrapPayload(sc.initial_payload);
      }
      if (!userSelectedRef.current) {
        const targetSid =
          sc.initial_session_id || sc.initial_payload?.sessions?.[0]?.session_id || null;
        if ((sc.preferred_workspace || targetSid) && selectedIdRef.current !== targetSid) {
          detailReqSeqRef.current++;
          selectedIdRef.current = null;
          setSelectedId(null);
          setDetail(null);
          setDiffData(null);
          setDetailError(false);
          setLoadingDetail(false);

          metaTsRef.current = '';
          cursorRef.current = 0;
        }
        if (targetSid) {
          selectedIdRef.current = targetSid;
          setSelectedId(targetSid);
          restoreComposer();
          void loadDetail(targetSid);
        }
      }
    };

    mcpBridge
      .connect(handleOpenResult)
      .then(() => {
        if (!mounted) return;
        window.setTimeout(async () => {
          if (!mounted || hostInitReceivedRef.current) return;
          try {
            const res = await mcpBridge.callTool<BootstrapPayload>('review_bootstrap', { limit: 25 });
            if (!mounted || hostInitReceivedRef.current) return;
            applyBootstrapPayload(res);
            if (!userSelectedRef.current && res.sessions?.[0]?.session_id) {
              const sid = res.sessions[0].session_id;
              selectedIdRef.current = sid;
              setSelectedId(sid);
              restoreComposer();
              void loadDetail(sid);
            }
          } catch {
            // ignore standalone preview
          }
        }, 180);
      })
      .catch(() => {
        // standalone preview outside host
      });

    return () => {
      mounted = false;
    };
  }, [applyBootstrapPayload, loadDetail]);

  useEffect(() => {
    if (ready && pinned.size) void loadSessions({ silent: true });
  }, [ready, pinned]);

  useEffect(()=>setAliasInput(null),[projectFilter]);
  useEffect(()=>setTargetRound(0), [query,bodySearch]);
  // Debounced server-side search & filter refresh
  const searchMounted = useRef(false);
  useEffect(() => {
    if (!searchMounted.current) {
      searchMounted.current = true;
      return;
    }
    const timer = window.setTimeout(() => {
      void loadSessions({
        q: query,
        archived: filterMode === 'archived',
        status: filterMode === 'all' || filterMode === 'archived' ? '' : filterMode,
        projectDir: projectFilter,
        offset: 0,
        append: false,
      });
    }, 220);
    return () => window.clearTimeout(timer);
  }, [source,bodySearch,query, filterMode, projectFilter]);

  // Adaptive single-flight polling (fixes M4)
  useEffect(() => {
    let active = true;
    let timer: number | null = null;
    let consecutiveFailures = 0;
    let polling = false;

    const nextInterval = () => {
      const base =
        selectedIdRef.current?.startsWith('run-')
          ? 700
          : isSelectedRunning
            ? 1300
            : hasAnyRunning
              ? 4000
              : 5000;
      return Math.min(30000, base * Math.pow(1.6, Math.min(consecutiveFailures, 3)));
    };

    const tick = async () => {
      if (!active || polling) return;
      polling = true;
      if (!document.hidden) {
        const tickId=selectedIdRef.current, tickSeq=detailReqSeqRef.current;
        try {
          const curSid = selectedIdRef.current;
          const seq = detailReqSeqRef.current;
          if (curSid && !loadingRef.current && needsSnapshot.current) {
            await loadDetail(curSid,true);
            if (needsSnapshot.current) throw new Error('Retry');
          } else if (curSid && !loadingRef.current) {
            const res = await mcpBridge.callTool<{
              found: boolean;
              meta_ts: string;
              delta: SessionDelta | null;
            }>('review_poll_session_delta', {
              session_id: curSid,
              lightweight:true, turn_limit: pageSize.current,
              after_cursor: cursorRef.current,
              after_meta_ts: metaTsRef.current,
            });
            if (!active) return;
            if (seq !== detailReqSeqRef.current || selectedIdRef.current !== curSid) {
              polling = false;
              timer = window.setTimeout(tick, nextInterval());
              return;
            }
            if (!res.found) { needsSnapshot.current=true; throw new Error('Session not found'); }
            if (selectedIdRef.current === curSid && res.found && res.delta) {
              setLastSync(new Date().toLocaleTimeString());
              const canonical = res.delta.summary?.session_id || res.delta.session_id;
              if (canonical && canonical !== curSid) {
                migrateSessionId(curSid, canonical);
              }
              if (res.delta.changed) {
                const box=document.querySelector('.turns-scroll');
                if (box && res.delta.updated_turns.length) {
                  if (box.scrollHeight-box.scrollTop-box.clientHeight>60) setUnread(true);
                  else requestAnimationFrame(()=>{if(selectedIdRef.current===curSid) box.scrollTop=box.scrollHeight});
                }
                metaTsRef.current = res.meta_ts || metaTsRef.current;
                cursorRef.current = res.delta.cursor;
                setDetail((prev) => (prev ? mergeDelta(prev, res.delta!) : prev));
                if (res.delta.summary) {
                  const sum = res.delta.summary;
                  setSessions((prev) =>
                    dedupeSessions(prev.map((s) => (s.session_id === sum.session_id || s.session_id === curSid ?
                      {...sum, match_round: s.match_round} : s)))
                  );
                }
              }
            }
          }
          consecutiveFailures = 0;
          if (!needsSnapshot.current) setDetailError(false);
        } catch {
          if (!active || selectedIdRef.current!==tickId || tickSeq!==detailReqSeqRef.current) { polling=false; if(active)timer=window.setTimeout(tick,nextInterval());return; }
          consecutiveFailures++;
          if (consecutiveFailures >= 2) setDetailError(true);
        }
      }
      polling = false;
      if (active) {
        timer = window.setTimeout(tick, nextInterval());
      }
    };

    timer = window.setTimeout(tick, nextInterval());

    const onVisibility = () => {
      if (!document.hidden && active) {
        if (timer) window.clearTimeout(timer);
        timer = window.setTimeout(tick, 120);
      }
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('focus', onVisibility);

    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('focus', onVisibility);
    };
  }, [isSelectedRunning, hasAnyRunning, migrateSessionId]);

  useListPolling(hasAnyRunning, loadSessions);

  // Lazy-load Overview tab ONLY when user clicks Overview
  const loadOverview = useCallback(
    async (projDir = overviewProject) => {
      setOverviewLoading(true);
      try {
        const res = await mcpBridge.callTool<OverviewPayload>('review_get_overview', {
          project_dir: projDir,
        });
        setOverview(res);
      } catch (err) {
        showToast(String(err));
      } finally {
        setOverviewLoading(false);
      }
    },
    [overviewProject, showToast]
  );

  const handleOpenOverview = () => {
    setTab('overview');
    if (!overview) void loadOverview(overviewProject);
  };

  // Dynamic efforts for a given model slug
  const availableModels = settings?.available_models ?? [];
  const getEffortsForModel = (slug: string) =>
    effortsFor(availableModels, slug).filter(value => value !== 'auto');

  const last=detail?.turns.at(-1);
  const confirmation = detail?.summary.status === 'awaiting_confirmation' && last?.status === 'awaiting_confirmation'
    ? last : undefined;
  const noticeSession = notices[0] && (detail?.summary.session_id === notices[0]
    ? detail.summary : sessions.find(s => s.session_id === notices[0]));
  const lastModel=last?.model || detail?.summary.model || '';
  const inherits=selectedModel==='@last' && !!lastModel && availableModels.some(m=>m.slug===lastModel);
  const sendModel=selectedModel==='@last'?(inherits?lastModel:''):selectedModel;
  const lastDepth=last?.effort || detail?.summary.reasoning_effort || '';
  const sendDepth=selectedEffort==='@last'?(inherits && getEffortsForModel(sendModel).includes(lastDepth)?lastDepth:'auto'):selectedEffort;
  const modelOptions=[...availableModels];
  for(const slug of [settings?.default_model,settings?.escalation_model]) {
    if (slug && !modelOptions.some(m=>m.slug===slug)) modelOptions.push({slug,display_name:slug,efforts:[]});
  }
  const detailMatchesSelected =
    Boolean(detail) &&
    Boolean(selectedId) &&
    (detail!.summary.session_id === selectedId || detail!.summary.active_run_id === selectedId);

  const projectMismatch = !!(projectFilter && detail && projectKey(detail.summary.project_dir) !== projectKey(projectFilter));
  const conflict = pending.conflict || record.conflict;
  const blocked = !!pendingText || conflict || reviewNeeded || needsSnapshot.current || projectMismatch ||
    !detailMatchesSelected || sending || isSelectedRunning || !prompt.trim();

  async function restoreReviewPrompt(turn: TurnDetail) {
    const sid = selectedIdRef.current;
    if (!sid) return;
    try {
      const full = turn.preview_only ? await expandTurn(turn) : turn;
      if (selectedIdRef.current !== sid || sendingRef.current || !record.check() || !pending.check() ||
          draft(sid).get().text || draft(sid, true).get().text) return;
      record.save({...draftContext(), text:full.prompt, savedAt:Date.now(), requestId:undefined});
    } catch (err) { showToast(String(err)); }
  }

  const handleSendFollowup = async () => {
    if (blocked || !detail || sendingRef.current || !record.check() || !pending.check()) return;
    const targetSid = detail.summary.session_id;
    if (selectedIdRef.current !== targetSid) return;
    const text = prompt.trim();
    const id = record.data.requestId || requestId();
    const original = record.data;
    sendingRef.current = true;
    setBusyWorkspace('');
    setSending(true);
    pending.save({ ...original, text, requestId: id });
    record.clear();
    try {
      const res = await dispatch(mcpBridge, 'review_send_followup', {
        session_id: targetSid, expected_revision: metaTsRef.current, expected_workspace: executionDir,
        mode, confirm_write: requestedMode === 'workspace-write',
        prompt: text, web_search: webSearch, model: sendModel || undefined,
        previous_model: inherits, inherited_effort: selectedEffort === '@last' && sendDepth !== 'auto',
        reasoning_effort: sendDepth !== 'auto' ? sendDepth : undefined,
      }, id);
      if (res.started) {
        if (draft(targetSid, true).get().requestId === id) pending.clear();
        if (res.warning) showToast(res.warning);
        void loadSessions({silent: true});
      } else {
        if (!res.uncertain && draft(targetSid, true).get().requestId === id) {
          pending.save({...original, text, requestId:undefined});
        }
        if (res.workspace_busy && selectedIdRef.current === targetSid) setBusyWorkspace(executionDir);
        else showToast(dispatchError(res, zh));
      }
      if (selectedIdRef.current === targetSid) {
        if (res.started) setAccess(null);
        void loadDetail(targetSid, true);
      }
    } finally {
      sendingRef.current = false;
      setSending(false);
    }
  };

  const handleCancelRun = async () => {
    if (!detailMatchesSelected || !detail) return;
    const sid = detail.summary.session_id;
    try {
      const res = await mcpBridge.callTool<{ message?: string }>('review_cancel_delegation', {
        session_id: sid, run_id: detail.summary.active_run_id || undefined,
      });
      showToast(res.message || 'Cancelled');
      void loadDetail(sid, true);
      void loadSessions({ silent: true });
    } catch (err) {
      showToast(String(err));
    }
  };

  const handleArchive = async (sid: string, archived: boolean) => {
    setSessions((prev) => prev.filter((s) => s.session_id !== sid));
    try {
      const res = await mcpBridge.callTool<{ ok: boolean; error?: string }>('review_archive_session', {
        session_id: sid,
        archived,
      });
      if (!res.ok) showToast(res.error || 'Archive failed');
      await loadSessions();
      if (res.ok && selectedIdRef.current === sid) {
        selectedIdRef.current = null;
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      showToast(String(err));
      void loadSessions();
    }
  };

  const purgeLocal = (ids: string[]) => {
    for (const id of ids) {
      clearDrafts(id);
      forgetConflict(id);
      positions.current.delete(id);
      activeIds.current.delete(id);
      dismiss(id);
    }
    setPinned(prev => {
      const next = new Set(prev);
      ids.forEach(id => next.delete(id));
      saveSet('pins', next);
      return next;
    });
  };
  const handleDeleteConfirmed = async (sid: string, removeWorktree: boolean, removeOutputs: boolean) => {
    setSessions((prev) => prev.filter((s) => s.session_id !== sid));
    try {
      const res = await mcpBridge.callTool<{ ok: boolean; error?: string; warning?: string }>(
        'review_delete_session',
        { session_id: sid, remove_worktree: removeWorktree, remove_outputs: removeOutputs }
      );
      if (res.ok) purgeLocal([sid]);
      if (!res.ok) showToast(res.error || 'Delete failed');
      else if (res.warning) showToast(res.warning);
      await loadSessions();
      if (res.ok && selectedIdRef.current === sid) {
        selectedIdRef.current = null;
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      showToast(String(err));
      void loadSessions();
    }
  };

  const handleOpenDiff = async () => {
    if (!detailMatchesSelected || !detail) return;
    const sid = detail.summary.session_id;
    setDiffData(null);
    setShowDiff(true);
    setDiffLoading(true);
    try {
      const res = await mcpBridge.callTool<WorktreeDiffPayload>('review_get_worktree_diff', {
        session_id: sid,
      });
      if (selectedIdRef.current === sid) setDiffData(res);
    } catch (err) {
      showToast(String(err));
    } finally {
      setDiffLoading(false);
    }
  };

  const handleRemoveWorktree = async () => {
    if (!detailMatchesSelected || !detail) return;
    const sid = detail.summary.session_id;
    try {
      const res = await mcpBridge.callTool<{ removed?: boolean; error?: string }>(
        'review_remove_worktree',
        { session_id: sid }
      );
      if (!res.removed) {
        showToast((zh ? '工作树已保留' : 'Worktree retained') + (res.error ? ' · ' + res.error : ''));
        return;
      }
      showToast(zh ? '工作树已移除' : 'Worktree removed');
      setShowDiff(false);
      void loadDetail(sid, true);
    } catch (err) {
      showToast(String(err));
    }
  };

  async function syncProject(sid: string) {
    try {
      const res = await mcpBridge.callTool<{ok:boolean;error?:string;warning?:string}>(
        'review_sync_project', {session_id:sid}
      );
      showToast(res.error || res.warning || (res.ok ? (zh?'项目已同步':'Project synced') : (zh?'同步失败':'Sync failed')));
      if (res.ok) void loadSessions({silent:true});
    } catch(err) { showToast(String(err)); }
  }
  async function lastPrompt(replay: boolean) {
    if (!detail) return;
    const sid = detail.summary.session_id;
    const item = [...detail.turns].reverse().find(turn => turn.prompt.trim());
    if (!item) return;
    try {
      const full = item.preview_only ? await expandTurn(item) : item;
      if (selectedIdRef.current !== sid) return;
      if (replay) setNewTask({workspace: detail.summary.project_dir, replay:full.prompt});
      else void copyText(full.prompt);
    } catch(err) { showToast(String(err)); }
  }

  const handleOpenDoctor = async () => {
    setShowDoctor(true);
    setDoctorLoading(true);
    try {
      const rep = await mcpBridge.callTool<DoctorReport>('review_run_doctor');
      setDoctorReport(rep);
    } catch (err) {
      showToast(String(err));
    } finally {
      setDoctorLoading(false);
    }
  };

  const handleOpenCleanup = async () => {
    setCleanupData(null);
    setShowCleanup(true);
    setCleanupLoading(true);
    try {
      const data = await mcpBridge.callTool<CleanupPayload>('review_cleanup_invalid_sessions', {
        action: 'preview',
      });
      setCleanupData(data);
    } catch (err) {
      showToast(String(err));
    } finally {
      setCleanupLoading(false);
    }
  };

  const handleRunCleanup = async (action: 'archive' | 'delete', sessionIds: string[]) => {
    setCleanupLoading(true);
    try {
      if (!cleanupData || !sessionIds.length) return;
      const data: CleanupPayload = { ...cleanupData, action, processed: [], errors: [], skipped: [] };
      for (let i = 0; i < sessionIds.length; i += 25) {
        const result = await mcpBridge.callTool<CleanupPayload>('review_cleanup_invalid_sessions', {
          action, session_ids: sessionIds.slice(i, i + 25),
        });
        if (action === 'delete') purgeLocal(result.processed);
        if (selectedIdRef.current && result.processed.includes(selectedIdRef.current)) closeSelection();
        data.processed.push(...result.processed);
        data.errors.push(...result.errors);
        data.skipped.push(...result.skipped);
        const done = new Set(data.processed);
        const remaining = cleanupData.sessions.filter(s => !done.has(s.session_id));
        setCleanupData({ ...data, sessions: remaining, count: remaining.length });
      }
      const summary = [
        (zh ? (action==='delete'?'已删除':'已归档') : action)+' '+data.processed.length,
        data.skipped.length && (zh?'跳过 ':'skipped ')+data.skipped.length,
        data.errors.length && (zh?'失败 ':'errors ')+data.errors.length
      ].filter(Boolean).join(' · ');
      showToast(summary);
      void loadSessions();
    } catch (err) {
      showToast(String(err));
    } finally {
      setCleanupLoading(false);
    }
  };

  const handleAddProject = async () => {
    if (!newProjectPath.trim()) return;
    try {
      const res = await mcpBridge.callTool<{ created: boolean; project_dir?:string; error?: string }>('review_create_project', {
        workspace_dir: newProjectPath.trim(),
      });
      if (!res.created) showToast(res.error || 'Failed');
      else {
        setShowNewProject(false);
        changeProject(res.project_dir || newProjectPath.trim());
        setNewProjectPath('');
        void loadSessions();
      }
    } catch (err) {
      showToast(String(err));
    }
  };

  const handleOpenFile = useCallback(
    async (filePath: string) => {
      const ok = await mcpBridge.openFileInAntigravity(filePath);
      if (!ok) showToast(filePath);
    },
    [showToast]
  );

  // Event delegation inside rendered Markdown (copy buttons & file:/// links)
  const handleMarkdownClick = useCallback(
    (e: MouseEvent) => {
      const target = e.target as HTMLElement | null;
      if (!target) return;
      const copyBtn = target.closest<HTMLButtonElement>('[data-copy]');
      if (copyBtn) {
        const raw = decodeURIComponent(copyBtn.dataset.copy || '');
        void copyText(raw);
        return;
      }
      const fileLink = target.closest<HTMLAnchorElement>('[data-open-file]');
      if (fileLink) {
        e.preventDefault();
        const uri = fileLink.dataset.openFile || '';
        void handleOpenFile(uri.replace(/^file:\/\/\//, ''));
      }
    },
    [copyText, handleOpenFile]
  );

  const organize = (id = '') => void showOrganization(id, () => {
    void loadSessions();
    if (selectedIdRef.current) void loadDetail(selectedIdRef.current, true);
  });
  const projectOptions = new Map(projects.map(p => [p.project_dir, p.project_name]));
  for (const s of sessions) if (s.project_dir) projectOptions.set(s.project_dir, s.project_name || s.project_dir);
  if (projectFilter && !projectOptions.has(projectFilter)) projectOptions.set(projectFilter, projectFilter);
  const visibleProjects=[...projectOptions.entries()].sort(([a],[b])=>
    (prefs[projectKey(b)]?.seen||0)-(prefs[projectKey(a)]?.seen||0));

  return (
    <div class="app-shell">
      {/* Top Bar */}
      <header class="topbar">
        <div class="topbar-row">
          <div class="topbar-left">
            <button
              type="button"
              class="btn-icon mobile-only"
              aria-label="Toggle sessions"
              onClick={() => setDrawerOpen((v) => !v)}
            >
              <IconMenu />
            </button>
            <span class="brand">
              <IconSpark class="brand-icon" />
              <span>{t(locale, 'appTitle')}</span>
            </span>
          </div>

          <nav class="seg-tabs topbar-tabs" aria-label="Primary">
            <button
              type="button"
              class={`seg-tab ${tab === 'review' ? 'active' : ''}`}
              onClick={() => setTab('review')}
            >
              {t(locale, 'tabReview')}
            </button>
            <button
              type="button"
              class={`seg-tab ${tab === 'overview' ? 'active' : ''}`}
              onClick={handleOpenOverview}
            >
              <IconChart /> {t(locale, 'tabOverview')}
            </button>
          </nav>

          <div class="topbar-right">
            <Quota openSettings={()=>setShowSettings(true)} count={globalRunning} initial={quota} ready={ready} running={hasAnyRunning} finished={finished} settings={settings} empty={t(locale, 'quotaEmpty')} />
            <button
              type="button"
              class="btn-primary btn-xs"
              onClick={openNew}
            >
              <IconPlus /> <span class="hide-xs">{t(locale, 'newSession')}</span>
            </button>
            <button
              type="button"
              class="btn-icon"
              aria-label={t(locale, 'doctor')}
              onClick={handleOpenDoctor}
              title={t(locale, 'doctor')}
            >
              <IconDoctor />
            </button>
            <button
              type="button"
              class="btn-icon"
              aria-label={t(locale, 'settings')}
              onClick={() => setShowSettings(true)}
              title={t(locale, 'settings')}
            >
              <IconSettings />
            </button>
          </div>
        </div>
      </header>

      {(listError || detailError) && <div class="sync-banner">{[listError && t(locale,'listLabel'), detailError && t(locale,'detailLabel')].filter(Boolean).join(' / ')} · {t(locale, 'syncRetry')}</div>}

      {notices.length > 0 && <div class="review-notice" role="status">
        <button class="btn-ghost truncate" onClick={() => locate(notices[0])}>
          {noticeSession && noticeSession.status === 'awaiting_confirmation'
            ? activity(noticeSession, Date.now(), locale)
            : zh ? '任务已结束' : 'Task finished'} · {noticeTitle(notices[0])}
        </button>
        {notices.length > 1 && <small>+{notices.length - 1}</small>}
        <button class="btn-ghost" aria-label={t(locale,'close')} onClick={() => dismiss(notices[0])}>×</button>
      </div>}

      {/* Body */}
      {tab === 'overview' ? (
        <main class="main-scroll">
          <OverviewTab
            locale={locale}
            overview={overview}
            loading={overviewLoading}
            projectFilter={overviewProject}
            onProjectChange={(dir) => {
              setOverviewProject(dir);
              void loadOverview(dir);
            }}
            onRefresh={() => void loadOverview(overviewProject)}
            onSelectSession={locate}
            onOpenFile={(p) => void handleOpenFile(p)}
          />
        </main>
      ) : (
        <div class="workspace">
          {drawerOpen && <div class="drawer-mask" onClick={() => setDrawerOpen(false)} />}
          <aside class={`sidebar ${drawerOpen ? 'open' : ''}`}>
            <div class="sidebar-top">
              <div class="search-box">
                <IconSearch class="search-ico" />
                <input
                  value={query}
                  placeholder={t(locale, 'searchPlaceholder')}
                  onInput={(e) => setQuery((e.target as HTMLInputElement).value)}
                />
                {query && (
                  <button type="button" class="btn-clear" aria-label="Clear search" onClick={() => setQuery('')}>
                    <IconClose />
                  </button>
                )}
              </div>

              <div class="filter-pills">
                <button
                  type="button"
                  class={`pill ${filterMode === 'all' ? 'active' : ''}`}
                  onClick={() => setFilterMode('all')}
                >
                  {t(locale, 'filterAll')}
                </button>
                <button
                  type="button"
                  class={`pill ${filterMode === 'running' ? 'active' : ''}`}
                  onClick={() => setFilterMode('running')}
                >
                  {t(locale, 'filterRunning')}
                </button>
                <button
                  type="button"
                  class={`pill ${filterMode === 'archived' ? 'active' : ''}`}
                  onClick={() => setFilterMode('archived')}
                >
                  {t(locale, 'filterArchived')} {archivedCount > 0 ? `(${archivedCount})` : ''}
                </button>
              </div>

              <div class="filter-pills">
                <select class="select-sm" aria-label={t(locale,'origin')} value={source} onChange={e=>setSource(e.currentTarget.value)}>
                  <option value="">{t(locale,'origin')}</option>
                  <option value="native">Codex</option><option value="review">Review</option>
                  <option value="mixed">{t(locale,'mixed')}</option><option value="unknown">?</option>
                </select>
                <select class="select-sm" aria-label={t(locale,'status')} value={filterMode} onChange={e=>setFilterMode(e.currentTarget.value as typeof filterMode)}>
                  {(['all','running','awaiting_confirmation','completed','aborted','failed','archived'] as const).map((mode,i)=>
                    <option value={mode}>{(zh?['全部状态','运行中','等待确认','已完成','已中断','异常','已归档']:['All states','Running','Awaiting confirmation','Done','Aborted','Failed','Archived'])[i]}</option>)}
                </select>
                <label class="small" title="project:… model:… after:YYYY-MM-DD before:YYYY-MM-DD file:…"><input type="checkbox" checked={bodySearch} onChange={e=>setBodySearch(e.currentTarget.checked)}/>{t(locale,'body')}</label>
              </div>
              <div class="proj-bar">
                <select class="select-sm full" aria-label={t(locale,'orderLabel')} value={order} onChange={e=>setOrder(e.currentTarget.value)}>
                  <option value="project">{t(locale,'byProject')}</option>
                  <option value="recent">{t(locale,'recentOrder')}</option>
                  <option value="status">{t(locale,'byStatus')}</option>
                </select>
                <button class="btn-ghost btn-xs" onClick={()=>organize()}>{t(locale,'organizeLabel')}</button>
              </div>
              <div class="proj-bar">
                <select
                  class="select-sm full"
                  aria-label={t(locale, 'allProjects')}
                  value={projectFilter}
                  onChange={e => changeProject(e.currentTarget.value)}
                >
                  <option value="">{t(locale, 'allProjects')}</option>
                  {visibleProjects.map(([dir, name]) => (
                    <option key={dir} value={dir}>
                      {prefs[projectKey(dir)]?.alias || name} · {dir}
                    </option>
                  ))}
                </select>
                {projectFilter && <button class="btn-ghost btn-xs" onClick={()=>setAliasInput(prefs[projectKey(projectFilter)]?.alias||'')}>{t(locale,'alias')}</button>}
                {(preferred || detail?.summary.project_dir) && <button class="btn-ghost btn-xs"
                  title={preferred || detail?.summary.project_dir}
                  onClick={()=>changeProject(projectFilter ? '' : preferred || detail?.summary.project_dir || '')}>
                  {t(locale,projectFilter?'clearLabel':'currentFolder')}
                </button>}
                <button
                  type="button"
                  class="btn-icon"
                  aria-label={t(locale, 'newProject')}
                  onClick={() => setShowNewProject(true)}
                  title={t(locale, 'newProject')}
                >
                  <IconFolder />
                </button>
              </div>
              {aliasInput!==null && projectFilter && <form class="proj-bar" onSubmit={e=>{
                e.preventDefault();setPrefs(rememberProject(projectFilter,aliasInput.trim()));setAliasInput(null);
              }}><input class="select-sm full" placeholder={projectFilter} value={aliasInput} onInput={e=>setAliasInput(e.currentTarget.value)}/>
                <button class="btn-ghost">{t(locale,'save')}</button><button type="button" class="btn-ghost" onClick={()=>setAliasInput(null)}>×</button></form>}
            </div>

            <div class="session-list">
              {sessions.length === 0 && !loadingList ? (
                <div class="empty-list">
                  <p>{t(locale, 'noSessions')}</p>
                  <span class="muted small">{t(locale, 'noSessionsHint')}</span>
                </div>
              ) : (
                <SessionList prefs={prefs} sessions={sessions} pinned={pinned} order={order} selectedId={selectedId}
                  locale={locale} select={id=>selectSession(id,true,sessions.find(row => row.session_id === id)?.match_round || 0)} />
              )}

              {hasMore && (
                <button
                  type="button"
                  class="btn-ghost full btn-xs"
                  disabled={loadingList}
                  onClick={() => void loadSessions({ offset: loadedCount.current, append: true })}
                >
                  {t(locale, 'loadMore')}
                </button>
              )}
            </div>

            <div class="sidebar-foot">
              <button type="button" class="btn-ghost btn-xs" onClick={handleOpenCleanup}>
                <IconTrash /> {t(locale, 'cleanupInvalid')}
              </button>
              <button
                type="button"
                class="btn-icon"
                aria-label={t(locale, 'refresh')}
                onClick={() => void loadSessions({ silent: true })}
                title={t(locale, 'refresh')}
              >
                <IconRefresh class={loadingList ? 'spin' : ''} />
              </button>
            </div>
          </aside>

          {/* Detail pane */}
          <section class="detail-pane">
            {!selectedId || (!detail && !loadingDetail) ? (
              <div class="detail-empty">
                <IconSpark class="empty-ico" />
                {selectedId && detailError ? <button class="btn-primary" onClick={()=>loadDetail(selectedId,false,true)}>{t(locale,'rebuild')}</button> : <p>{t(locale, 'selectSessionHint')}</p>}
                <button type="button" class="btn-primary" onClick={openNew}>
                  <IconPlus /> {t(locale, 'newSession')}
                </button>
              </div>
            ) : loadingDetail && !detail ? (
              <div class="detail-empty"><div class="spinner" /></div>
            ) : (
              detail && (
                <>
                  <div class="detail-head">
                    <div class="dh-info">
                      <div class="dh-title-row">
                        <span class={`dot dot-${detail.summary.status}`} />
                        <h2 class="dh-title truncate">{detail.summary.title}</h2>
                        {detail.summary.isolation_mode && (
                          <span class={`mode-tag mode-${detail.summary.isolation_mode}`}>
                            {detail.summary.isolation_mode}
                          </span>
                        )}
                      </div>
                      <div class="dh-meta muted small">
                        <span class={confirmation ? 'confirmation-label' : ''}>{activity(detail.summary,Date.now(),locale)}</span>
                        <span>{fmtRelTime(detail.summary.updated_at,locale)}</span>
                        {!confirmation && detail.summary.task_started_at && <span>{t(locale,'startedLabel')} {new Date(detail.summary.task_started_at).toLocaleString()}</span>}
                        <span class="mono truncate">{detail.summary.project_name}</span>
                        {detail.summary.git_branch && <span class="mono">@{detail.summary.git_branch}</span>}
                        {!confirmation && detail.summary.model && <span class="mono">{detail.summary.model}</span>}
                        {detail.summary.total_tokens > 0 && (
                          <span class="mono tabular">{fmtTokens(detail.summary.total_tokens)} tok</span>
                        )}
                      </div>
                    </div>

                    <div class="dh-actions">
                      <button class="btn-ghost btn-xs" disabled={!detailMatchesSelected} onClick={()=>{
                        const next = new Set(pinned);
                        const id = detail.summary.session_id;
                        if (next.has(id)) next.delete(id); else next.add(id);
                        setPinned(next);
                        saveSet('pins',next);
                      }}>{t(locale,pinned.has(detail.summary.session_id)?'unpinItem':'pinItem')}</button>
                      <button class="btn-ghost btn-xs" disabled={!detailMatchesSelected} onClick={()=>organize(detail.summary.session_id)}>{t(locale,'assignment')}</button>
                      {(detail.summary.worktree_path || (detail.summary.is_delegated && detail.summary.isolation_mode === 'workspace-write')) && (
                        <button
                          type="button"
                          class="btn-ghost btn-xs"
                          disabled={!detailMatchesSelected}
                          onClick={handleOpenDiff}
                        >
                          <IconDiff /> {t(locale, 'viewDiff')}
                        </button>
                      )}
                      {isSelectedRunning ? (
                        <button
                          type="button"
                          class="btn-danger btn-xs"
                          disabled={!detailMatchesSelected || !detail.summary.active_run_id || detail.summary.activity === 'cancelling' || detail.summary.activity?.startsWith('desktop_')}
                          onClick={handleCancelRun}
                        >
                          <IconStop /> {detail.summary.activity === 'stop_failed' ? (zh ? '重试取消' : 'Retry stop') : detail.summary.active_run_id ? t(locale, 'cancelRun') : (zh ? '外部任务' : 'External task')}
                        </button>
                      ) : (
                        <>
                          <button
                            type="button"
                            class="btn-icon"
                            disabled={!detailMatchesSelected}
                            aria-label={detail.summary.archived ? t(locale, 'restore') : t(locale, 'archive')}
                            onClick={() =>
                              void handleArchive(detail.summary.session_id, !detail.summary.archived)
                            }
                            title={detail.summary.archived ? t(locale, 'restore') : t(locale, 'archive')}
                          >
                            <IconArchive />
                          </button>
                          <button
                            type="button"
                            class="btn-icon"
                            disabled={!detailMatchesSelected}
                            aria-label={t(locale, 'delete')}
                            onClick={() => setConfirmDeleteId(detail.summary.session_id)}
                            title={t(locale, 'delete')}
                          >
                            <IconTrash />
                          </button>
                        </>
                      )}
                    </div>
                  </div>

                  <details class="read-info" key={detail.summary.session_id}>
                    <summary>{sessionSource(detail.summary)} · {detail.summary.round_count} {locale.startsWith('zh') ? '轮' : 'turns'} · {t(locale,'diagnostics')}</summary>
                    <div>{detail.path_source === 'sqlite' ? 'Codex SQLite' : detail.path_source === 'stale_index'
                      ? t(locale,'staleIndex') : detail.path_source === 'scan' ? t(locale,'scanned') : 'Review'}
                      {' · '}{detail.candidate_count ?? 0} {locale.startsWith('zh') ? '个记录文件' : 'files'}
                      {' · '}{detailError ? t(locale,'syncRetry') : t(locale,'syncedAt') + ' ' + lastSync}</div>
                    <div class="task-actions">
                      <button class="btn-ghost btn-xs" onClick={() => lastPrompt(false)}>{zh?'复制提示词':'Copy prompt'}</button>
                      <button class="btn-ghost btn-xs" onClick={() => lastPrompt(true)}>{zh?'重新发起':'Start again'}</button>
                      <button class="btn-ghost btn-xs" disabled={!executionDir} onClick={() => handleOpenFile(executionDir)}>
                        {zh?'打开工作目录':'Open workspace'}</button>
                      <button class="btn-ghost btn-xs" disabled={isSelectedRunning || !detail.summary.project_dir}
                        onClick={() => syncProject(detail.summary.session_id)}>{zh?'重新同步项目':'Sync project'}</button>
                    </div>
                    <code>{detail.rollout_path}</code>
                    {detail.rollout_path && <button class="btn-ghost btn-xs" onClick={()=>{
                      const folder=detail.rollout_path!.replace(/[\\/][^\\/]+$/,'');
                      void handleOpenFile(folder);
                    }}>{t(locale,'folder')}</button>}
                    <button class="btn-ghost btn-xs" onClick={()=>loadDetail(detail.summary.session_id,true,true)}>{t(locale,'rebuild')}</button>
                  </details>
                  {confirmation
                    ? <div class="result-summary" role="status"><ProfileNotice key={confirmation.turn_id} turn={confirmation} locale={locale} current /></div>
                    : <ResultSummary locale={locale} detail={detail} copy={copyText} />}
                  {/* Open Reading Turns Stream */}
                  <div class="reading-bar">
                    {matches.nav}
                    <select class="select-xs" value="" onChange={e=>{
                      const n=e.currentTarget.value;
                      document.getElementById('round-'+n)?.scrollIntoView({block:'start'});
                      e.currentTarget.value='';
                    }}>
                      <option value=""># {detail.summary.round_count}</option>
                      {detail.turns.map(turn=><option value={turn.round_index}>#{turn.round_index} {clipText(turn.prompt,18)}</option>)}
                    </select>
                    <button class={'pill pill-xs '+(simple?'active':'')} onClick={()=>setSimple(v=>!v)}>{t(locale,'simple')}</button>
                    <button class="pill pill-xs" onClick={()=>setFoldEpoch(v=>v+1)}>{t(locale,'foldAll')}</button>
                    <button class={'pill pill-xs '+(unread?'active':'')} onClick={()=>{
                      const box=document.querySelector('.turns-scroll');if(box)box.scrollTop=box.scrollHeight;setUnread(false);
                    }}>↓ {t(locale,unread?'newMessages':'latest')}</button>
                  </div>
                  <div class={'turns-scroll'+(simple?' simple-view':'')} onClick={handleMarkdownClick} onScroll={e=>{
                    const box=e.currentTarget;
                    if(selectedIdRef.current!==detail.summary.session_id)return;
                    positions.current.set(detail.summary.session_id,{top:box.scrollTop,size:pageSize.current});
                    if(box.scrollHeight-box.scrollTop-box.clientHeight<40)setUnread(false);
                  }}>
                    <div class="turns-inner">
                      {matches.extra && <small class="muted">{zh ? '历史命中单独显示' : 'Older match shown separately'}</small>}
                      {detail.turns[0]?.round_index > 1 && <button class="btn-ghost earlier" disabled={paging}
                        onClick={loadEarlier}>{t(locale, 'earlier')} · {detail.turns[0].round_index - 1}</button>}
                      {matches.turns.map((turn) => (
                        <TurnView
                          key={turn.turn_id+":"+foldEpoch}
                          turn={turn}
                          profileShownAbove={confirmation?.turn_id === turn.turn_id}
                          onExpand={()=>expandTurn(turn)}
                          locale={locale}
                          baseDir={
                            turn.worktree_path ||
                            detail.summary.worktree_path ||
                            detail.summary.execution_dir || detail.summary.project_dir
                          }
                          onOpenFile={handleOpenFile}
                          onSendToAgy={async (text) => {
                            const ok = await mcpBridge.sendMessageToChat(
                              `请根据以下 Codex 复核意见进行检查与优化：\n\n${text}`
                            );
                            if (ok) showToast(t(locale, 'sentToast'));
                          }}
                          onAttachContext={async (text) => {
                            const ok = await mcpBridge.attachToContext(
                              text,
                              `Codex Review · ${clipText(detail.summary.title, 28)}`
                            );
                            if (ok) showToast(t(locale, 'attachedToast'));
                          }}
                          onCopy={(text) => void copyText(text)}
                        />
                      ))}
                    </div>
                  </div>

                  {/* Sticky Follow-up Composer */}
                  {!detail.summary.archived && (
                    <div class="composer">
                      <div class="target-bar">
                        <span class="destination" title={executionDir}>{zh ? '执行目录' : 'Workspace'} · {executionDir}</span>
                        {mode === 'worktree' ? <small>{t(locale,'modeWorktree')}</small> :
                          <select class="select-xs" aria-label={zh?'续聊权限':'Follow-up access'}
                            value={mode} disabled={sending || isSelectedRunning} onChange={e=>{
                              const next = e.currentTarget.value as IsolationMode;
                              if (mode === 'read-only' && next === 'workspace-write') {
                                e.currentTarget.value = mode;
                                setWriteConfirm(detail.summary.session_id);
                              } else setAccess({mode:next,dir:executionDir});
                            }}>
                            <option value="read-only">{t(locale,'modeReadOnly')}</option>
                            <option value="workspace-write">{t(locale,'modeWrite')}</option>
                          </select>}
                      </div>
                      {projectMismatch && <div class="sync-banner">
                        {zh?'会话不属于当前项目，发送已暂停':'Conversation is outside this project. Sending paused.'}
                        <button class="btn-ghost" onClick={() => changeProject(detail.summary.project_dir)}>
                          {zh?'切换到此项目':'Use this project'}</button>
                      </div>}
                      <RouteHint locale={locale} settings={settings} model={sendModel} previous={inherits}
                        fallback={selectedModel==='@last'&&!inherits} effort={sendDepth} inheritedEffort={selectedEffort==='@last' && sendDepth !== 'auto'} mode={mode}/>
                      <DraftNotice locale={locale} record={record}/>
                      <DraftNotice locale={locale} record={pending}/>
                      {detail.summary.activity === 'writer_wait' && <div class="sync-banner" role="status">
                        {zh ? '等待会话释放，将在原会话自动重试。无需关闭面板或重复发送。'
                          : 'Waiting to resume this conversation. Keep the panel open. No need to send again.'}
                      </div>}
                      {detail.summary.activity?.startsWith('desktop_') && <div class="sync-banner" role="status">
                        {zh ? '复审由 Codex 桌面端处理。请勿重发，移除排队消息或停止任务请到桌面原会话。'
                          : 'Check the original conversation in Codex Desktop to remove or stop this review. Do not resend.'}
                      </div>}
                      {last?.prompt && ['thread_writer_busy','thread_changed','desktop_profile_mismatch','desktop_unverified','desktop_withdrawn'].includes(last.error_code || '') &&
                        !isSelectedRunning && !sending && !prompt && !pendingText && !conflict && detailMatchesSelected &&
                        <div class="sync-banner">
                          <span>{confirmation
                            ? (zh ? '恢复草稿后需手动发送' : 'Restoring the draft does not send it')
                            : (zh ? '请核对最新消息后再继续' : 'Check recent messages before resuming')}</span>
                          <button class="btn-ghost" onClick={() => void restoreReviewPrompt(last)}>
                            {zh ? '恢复原会话草稿' : 'Restore follow-up draft'}
                          </button>
                        </div>}
                      {busyWorkspace && busyWorkspace === executionDir &&
                        <WorkspaceReminder workspace={busyWorkspace} locale={locale}/>}
                      {reviewNeeded && <div class="sync-banner">{t(locale,'newer')}{newRounds > 0 && (zh ? ` · 新增 ${newRounds} 轮` : ` · ${newRounds} new turn(s)`)} <button class="btn-ghost" disabled={conflict} onClick={()=>record.save({...record.data,...draftContext()})}>{t(locale,'reviewed')}</button></div>}
                      {pendingText && !sending && !conflict && <div class="sync-banner">
                        <span class="truncate">{pendingText.slice(0,80)}</span>
                        <button class="btn-ghost" onClick={()=>{
                          const next=[prompt,pendingText].filter(Boolean).join('\n\n');
                          record.save({
                            ...(reviewNeeded ? record.data : pending.data), text:next,
                            requestId:prompt ? undefined : pending.data.requestId,
                          });
                          pending.clear();
                        }}>{t(locale,'recover')}</button>
                        <button class="btn-ghost" onClick={pending.clear}>×</button>
                      </div>}
                      <textarea
                        rows={2} disabled={record.conflict}
                        value={prompt}
                        placeholder={t(locale, 'composerPlaceholder')}
                        onInput={(e) => {
                          const val = (e.target as HTMLTextAreaElement).value;
                          if (selectedIdRef.current !== selectedId) return;
                          record.save({...(prompt.trim() ? record.data : draftContext()), text:val, savedAt:Date.now(), requestId:undefined});
                        }}
                        onKeyDown={(e) => {
                          if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                            e.preventDefault();
                            void handleSendFollowup();
                          }
                        }}
                      />
                      {prompt && <div class="target-bar"><small class="muted">{zh?'草稿':'Draft'} {record.data.savedAt && new Date(record.data.savedAt).toLocaleTimeString()}</small><button class="btn-ghost clear-draft" disabled={record.conflict} onClick={record.clear}>{t(locale,'clearDraft')}</button></div>}
                      <div class="composer-bar">
                        <div class="composer-opts">
                          <select
                            class="select-xs"
                            aria-label="Model"
                            value={selectedModel}
                            onChange={(e) => {
                              const nextM = (e.target as HTMLSelectElement).value;
                              setSelectedModel(nextM);
                              setSelectedEffort(nextM==='@last'?'@last':'auto');
                            }}
                          >
                            <option value="@last">{t(locale,'lastModel')} · {lastModel || '—'}</option>
                            <option value="">{t(locale, 'modelAuto')}</option>
                            {modelOptions.map((m) => (
                              <option key={m.slug} value={m.slug}>
                                {m.display_name || m.slug}
                              </option>
                            ))}
                          </select>
                          <select
                            class="select-xs"
                            aria-label="Effort"
                            value={selectedEffort}
                            onChange={(e) => setSelectedEffort((e.target as HTMLSelectElement).value)}
                          >
                            {selectedModel==='@last' && <option value="@last">{t(locale,'lastDepth')} · {inherits && getEffortsForModel(sendModel).includes(lastDepth)?lastDepth:'Auto'}</option>}
                            <option value="auto">{t(locale, 'effortAuto')}</option>
                            {getEffortsForModel(sendModel).map((eff) => (
                              <option key={eff} value={eff}>{effortLabel(locale, eff)}</option>
                            ))}
                          </select>
                          <button
                            class={`pill pill-xs ${webSearch ? 'active' : ''}`}
                            onClick={() => setWebSearch((v) => !v)}
                            type="button"
                          >
                            <IconGlobe /> {t(locale, 'webSearch')}
                          </button>
                        </div>
                        <button
                          type="button"
                          class="btn-primary btn-xs"
                          disabled={blocked}
                          onClick={() => void handleSendFollowup()}
                        >
                          <IconSend /> {t(locale, 'send')}
                        </button>
                      </div>
                    </div>
                  )}
                </>
              )
            )}
          </section>
        </div>
      )}

      {/* Modals */}
      {showSettings && settings && (
        <SettingsModal
          locale={locale}
          settings={settings}
          onRefresh={async () => {
            const updated = await mcpBridge.callTool<ReviewSettings>('review_get_settings', { refresh_models: true });
            if (!updated.available_models?.length) throw t(locale, 'noModels');
            setSettings(prev => prev && ({ ...prev, available_models: updated.available_models }));
            showToast(t(locale, 'refreshModels') + ' · ' + updated.available_models.length);
          }}
          onSave={async (patch) => {
            const updated = await mcpBridge.callTool<ReviewSettings>('review_update_settings', patch);
            setSettings(updated);
            showToast(t(locale, 'saved'));
          }}
          onPruneWorktrees={async (paths:string[]) => {
            const res = await mcpBridge.callTool<{
              removed?: string[];
              skipped_running?: string[];
              protected?: string[];
              errors?: string[];
            }>('review_prune_worktrees', {paths});
            const retained = [...(res.skipped_running || []), ...(res.protected || [])];
            const removed = res.removed?.length ?? 0;
            const message = zh ? `已移除 ${removed} 个工作树` : `Removed ${removed} worktree(s)`;
            if (removed) {
              void loadSessions({silent:true});
              if (selectedIdRef.current) void loadDetail(selectedIdRef.current,true);
            }
            if (retained.length || res.errors?.length) {
              throw new Error([message,
                retained.length && (zh ? '已保留 ' : 'Retained ') + retained.join(', '),
                ...(res.errors || []),
              ].filter(Boolean).join(' · '));
            }
            showToast(message);
          }}
          onClose={() => setShowSettings(false)}
        />
      )}

      {showDoctor && (
        <DoctorModal
          locale={locale}
          report={doctorReport}
          loading={doctorLoading}
          onRefresh={handleOpenDoctor}
          onClose={() => setShowDoctor(false)}
        />
      )}

      {showDiff && (
        <DiffModal
          locale={locale}
          diff={diffData}
          loading={diffLoading}
          onClose={() => setShowDiff(false)}
          onOpenFile={(p) => void handleOpenFile(p)}
          onRemoveWorktree={handleRemoveWorktree}
        />
      )}

      {showCleanup && (
        <CleanupModal
          locale={locale}
          data={cleanupData}
          loading={cleanupLoading}
          onAction={handleRunCleanup}
          onClose={() => setShowCleanup(false)}
        />
      )}

      {writeConfirm && writeConfirm === selectedId && (
        <ConfirmModal locale={locale} danger={false}
          title={zh ? '允许在工作目录写入？' : 'Allow workspace writes?'}
          message={executionDir}
          onCancel={() => setWriteConfirm(null)}
          onConfirm={() => { setAccess({mode:'workspace-write',dir:executionDir}); setWriteConfirm(null); }}
        />
      )}

      {confirmDeleteId && (
        <DeleteSessionDialog locale={locale} worktree={!!detail?.summary.worktree_path}
          onCancel={() => setConfirmDeleteId(null)}
          onConfirm={async (removeWorktree:boolean,removeOutputs:boolean) => {
            const sid = confirmDeleteId;
            setConfirmDeleteId(null);
            await handleDeleteConfirmed(sid,removeWorktree,removeOutputs);
          }}
        />
      )}

      {newTask && <NewSessionDialog locale={locale} task={newTask} modelOptions={modelOptions}
        visibleProjects={visibleProjects} settings={settings} onClose={() => setNewTask(null)}
        onStarted={(id, dir, warning) => {
          setNewTask(null);
          setQuery(''); setFilterMode('all'); setSource('');
          changeProject(dir);
          if (id) selectSession(id);
          if (warning) showToast(warning);
          void loadSessions({ q:'', status:'', archived:false, projectDir:dir });
        }} />}

      {showNewProject && (
        <div class="modal-backdrop" onClick={() => setShowNewProject(false)}>
          <div
            class="modal-panel modal-sm"
            role="dialog"
            aria-modal="true"
            aria-labelledby="new-proj-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div class="modal-head">
              <h3 id="new-proj-title">{t(locale, 'newProject')}</h3>
              <button
                type="button"
                class="btn-icon"
                aria-label={t(locale, 'close')}
                onClick={() => setShowNewProject(false)}
              >
                <IconClose />
              </button>
            </div>
            <div class="modal-body form-grid">
              <label class="field">
                <span>Workspace</span>
                <input
                  value={newProjectPath}
                  placeholder={t(locale, 'workspacePlaceholder')}
                  onInput={(e) => setNewProjectPath((e.target as HTMLInputElement).value)}
                />
              </label>
            </div>
            <div class="modal-foot">
              <button type="button" class="btn-ghost" onClick={() => setShowNewProject(false)}>
                {t(locale, 'cancel')}
              </button>
              <button type="button" class="btn-primary" onClick={() => void handleAddProject()}>
                {t(locale, 'save')}
              </button>
            </div>
          </div>
        </div>
      )}

      {toast && <div class="toast" role="status">{toast}</div>}
    </div>
  );
}
