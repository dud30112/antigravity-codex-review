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
import { extractReviewFindings, renderMarkdown } from './markdown';
import { OverviewTab } from './components/OverviewTab';
import { DiffModal } from './components/DiffModal';
import { CleanupModal, DoctorModal, SettingsModal } from './components/SettingsModal';
import { ConfirmModal } from './components/ConfirmModal';
import {
  IconArchive,
  IconChart,
  IconChevron,
  IconClose,
  IconCopy,
  IconDiff,
  IconDoctor,
  IconFile,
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
  IconTerminal,
  IconTrash,
} from './components/Icons';

import { fmtRelTime, fmtTokens } from './format';

function ResultSummary({detail,copy}:{detail:SessionDetail;copy:(text:string)=>void}) {
  const turn = [...detail.turns].reverse().find(t => !t.compacted || t.assistant_messages.length || t.error_reason);
  if (!turn || detail.summary.status === 'running') return null;
  const result = turn.error_reason || turn.assistant_messages.filter(m=>m.phase !== 'commentary').map(m=>m.text).join('\n');
  if (!result) return null;
  return <details class="result-summary" key={detail.summary.session_id}>
    <summary>最新结果 · {turn.changed_file_count} 个文件 · {turn.command_count} 条命令</summary>
    <p>{clipText(result,240)}</p>
    <button class="btn-ghost btn-xs" onClick={()=>copy(result)}>复制完整结果</button>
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

function MarkdownBlock({ text }: { text: string }) {
  const html = useMemo(() => renderMarkdown(text), [text]);
  return <div class="md-body" dangerouslySetInnerHTML={{ __html: html }} />;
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
  const [finished, setFinished] = useState(0);
  const activeIds = useRef(new Set<string>());

  // Filters
  const [query, setQuery] = useState('');
  const [filterMode, setFilterMode] = useState<'all' | 'running' | 'archived' | 'delegated' | 'local' | 'failed'>('all');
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
  const draftsRef = useRef<Record<string, string>>({});
  const promptRef = useRef('');
  const hostInitReceivedRef = useRef(false);
  const userSelectedRef = useRef(false);

  // Composer state
  const [prompt, setPrompt] = useState('');
  promptRef.current = prompt;
  const [selectedModel, setSelectedModel] = useState('');
  const [selectedEffort, setSelectedEffort] = useState('auto');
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

  // New Review modal (independent controls!)
  const [showNewSession, setShowNewSession] = useState(false);
  const [newWs, setNewWs] = useState('');
  const [newTitle, setNewTitle] = useState('');
  const [newPrompt, setNewPrompt] = useState('');
  const [newMode, setNewMode] = useState<IsolationMode>('read-only');
  const [newModel, setNewModel] = useState('');
  const [newEffort, setNewEffort] = useState('auto');
  const [newWebSearch, setNewWebSearch] = useState(false);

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
    if (draftsRef.current[oldId] && !draftsRef.current[newId]) {
      draftsRef.current[newId] = draftsRef.current[oldId];
      delete draftsRef.current[oldId];
    }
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
        const q = opts?.q ?? query;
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
            query: q, limit: Math.min(200, target - rows.length), offset: offset + rows.length,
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
    [query, filterMode, projectFilter, showToast, pinned]
  );

  const loadDetail = useCallback(
    async (sid: string, silent = false) => {
      const reqSeq = ++detailReqSeqRef.current;
      if (!silent) {
        pageSize.current = PAGE;
        setLoadingDetail(true);
      }
      try {
        const res = await mcpBridge.callTool<{
          found: boolean;
          meta_ts: string;
          detail: SessionDetail | null;
        }>('review_get_session_detail', { session_id: sid, turn_limit: pageSize.current });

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
          setDetail(res.detail);
          setLastSync(new Date().toLocaleTimeString());
          setSessions(rows => rows.map(row => row.session_id === canonical ? res.detail!.summary : row));
          if (!silent && res.detail.summary.round_count > PAGE) requestAnimationFrame(() => {
            const box = document.querySelector('.turns-scroll');
            if (box && selectedIdRef.current === canonical) box.scrollTop = box.scrollHeight;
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
        if (!silent && reqSeq === detailReqSeqRef.current) setLoadingDetail(false);
      }
    },
    [migrateSessionId, showToast]
  );

  const loadEarlier = async () => {
    const id = selectedIdRef.current;
    const before = detail?.turns[0]?.round_index;
    if (!id || !before || paging) return;
    const seq = detailReqSeqRef.current;
    setPaging(true);
    try {
      const res = await mcpBridge.callTool<{detail: SessionDetail | null; meta_ts: string}>(
        'review_get_session_detail', {session_id: id, turn_limit: PAGE, before_round: before}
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
    (sid: string, fromUser = true) => {
      if (fromUser) userSelectedRef.current = true;
      // Save current draft before switching
      if (selectedIdRef.current) {
        draftsRef.current[selectedIdRef.current] = prompt;
      }
      selectedIdRef.current = sid;
      setSelectedId(sid);
      setPrompt(draftsRef.current[sid] ?? '');
      // Reset old detail/cursor/diff immediately so stale data can never be operated on (fixes C3)
      setDetail(null);
      setDiffData(null);
      cursorRef.current = 0;
      metaTsRef.current = '';
      setTab('review');
      setDrawerOpen(false);
      void loadDetail(sid);
    },
    [loadDetail, prompt]
  );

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
        if (sc.preferred_workspace && selectedIdRef.current !== targetSid) {
          if (selectedIdRef.current) draftsRef.current[selectedIdRef.current] = promptRef.current;
          detailReqSeqRef.current++;
          selectedIdRef.current = null;
          setSelectedId(null);
          setDetail(null);
          setDetailError(false);
          setLoadingDetail(false);
          setPrompt(targetSid ? draftsRef.current[targetSid] || '' : '');
          metaTsRef.current = '';
          cursorRef.current = 0;
        }
        if (targetSid) {
          selectedIdRef.current = targetSid;
          setSelectedId(targetSid);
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
  }, [query, filterMode, projectFilter]);

  // Adaptive single-flight polling (fixes M4)
  const isSelectedRunning =
    detail?.summary.status === 'running' || Boolean(detail?.summary.active_run_id);
  const hasAnyRunning = useMemo(
    () => isSelectedRunning || sessions.some((s) => s.status === 'running' || Boolean(s.active_run_id)),
    [isSelectedRunning, sessions]
  );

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
        try {
          const curSid = selectedIdRef.current;
          const seq = detailReqSeqRef.current;
          if (curSid) {
            const res = await mcpBridge.callTool<{
              found: boolean;
              meta_ts: string;
              delta: SessionDelta | null;
            }>('review_poll_session_delta', {
              session_id: curSid,
              turn_limit: pageSize.current,
              after_cursor: cursorRef.current,
              after_meta_ts: metaTsRef.current,
            });
            if (!active) return;
            if (seq !== detailReqSeqRef.current || selectedIdRef.current !== curSid) {
              polling = false;
              timer = window.setTimeout(tick, nextInterval());
              return;
            }
            if (!res.found) throw new Error('Session not found');
            if (selectedIdRef.current === curSid && res.found && res.delta) {
              setLastSync(new Date().toLocaleTimeString());
              const canonical = res.delta.summary?.session_id || res.delta.session_id;
              if (canonical && canonical !== curSid) {
                migrateSessionId(curSid, canonical);
              }
              if (res.delta.changed) {
                metaTsRef.current = res.meta_ts || metaTsRef.current;
                cursorRef.current = res.delta.cursor;
                setDetail((prev) => (prev ? mergeDelta(prev, res.delta!) : prev));
                if (res.delta.summary) {
                  const sum = res.delta.summary;
                  setSessions((prev) =>
                    dedupeSessions(prev.map((s) => (s.session_id === sum.session_id || s.session_id === curSid ? sum : s)))
                  );
                }
              }
            }
          }
          consecutiveFailures = 0;
          setDetailError(false);
        } catch {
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

  useEffect(() => {
    if (!detail || sessions.some(row => row.session_id === detail.summary.session_id)) return;
    if (isSelectedRunning) activeIds.current.add(detail.summary.session_id);
    else if (activeIds.current.delete(detail.summary.session_id)) setFinished(n => n + 1);
  }, [detail, isSelectedRunning, sessions]);

  useEffect(() => {
    let completed = false;
    for (const row of sessions) {
      const id = row.session_id;
      if (row.status === 'running' || row.active_run_id) activeIds.current.add(id);
      else if (activeIds.current.delete(id)) completed = true;
    }
    if (completed) setFinished(n => n + 1);
  }, [sessions]);

  // Independent list timer: slow detail calls cannot block background jobs.
  useEffect(() => {
    let stopped = false;
    let busy = false;
    let timer: number;
    const interval = hasAnyRunning ? 5000 : 15000;
    const schedule = (delay: number) => {
      window.clearTimeout(timer);
      if (!stopped && !document.hidden) timer = window.setTimeout(tick, delay);
    };
    const tick = async () => {
      if (busy || stopped || document.hidden) return;
      busy = true;
      try { await loadSessions({ silent: true }); }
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
  }, [hasAnyRunning, loadSessions]);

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

  const detailMatchesSelected =
    Boolean(detail) &&
    Boolean(selectedId) &&
    (detail!.summary.session_id === selectedId || detail!.summary.active_run_id === selectedId);

  const handleSendFollowup = async () => {
    if (isSelectedRunning || !detailMatchesSelected || !detail || !prompt.trim() || sending) return;
    const targetSid = detail.summary.session_id;
    setSending(true);
    const text = prompt.trim();
    setPrompt('');
    draftsRef.current[targetSid] = '';
    try {
      const res = await mcpBridge.callTool<{ started: boolean; error?: string }>('review_send_followup', {
        session_id: targetSid,
        expected_revision: metaTsRef.current,
        prompt: text,
        web_search: webSearch,
        model: selectedModel || undefined,
        reasoning_effort: selectedEffort !== 'auto' ? selectedEffort : undefined,
      });
      if (!res.started) {
        if (selectedIdRef.current === targetSid) setPrompt(text);
        draftsRef.current[targetSid] = text;
        if (selectedIdRef.current === targetSid) void loadDetail(targetSid, true);
        showToast(res.error || 'Failed to send follow-up');
      } else {
        void loadDetail(targetSid, true);
        void loadSessions({ silent: true });
      }
    } catch (err) {
      if (selectedIdRef.current === targetSid) setPrompt(text);
      draftsRef.current[targetSid] = text;
      showToast(String(err));
    } finally {
      setSending(false);
    }
  };

  const handleCreateSession = async () => {
    if (!newWs.trim() || !newPrompt.trim()) return;
    setSending(true);
    try {
      const res = await mcpBridge.callTool<{ started: boolean; run_id?: string; error?: string }>(
        'review_create_session',
        {
          workspace_dir: newWs.trim(),
          prompt: newPrompt.trim(),
          title: newTitle.trim(),
          mode: newMode,
          web_search: newWebSearch,
          model: newModel || undefined,
          reasoning_effort: newEffort !== 'auto' ? newEffort : undefined,
        }
      );
      if (!res.started) {
        showToast(res.error || 'Failed to start session');
        return;
      }
      setShowNewSession(false);
      setNewPrompt('');
      setNewTitle('');
      await loadSessions({ offset: 0, append: false });
      if (res.run_id) {
        selectSession(res.run_id, true);
      }
    } catch (err) {
      showToast(String(err));
    } finally {
      setSending(false);
    }
  };

  const handleCancelRun = async () => {
    if (!detailMatchesSelected || !detail) return;
    const sid = detail.summary.session_id;
    try {
      const res = await mcpBridge.callTool<{ message?: string }>('review_cancel_delegation', {
        session_id: sid,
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

  const handleDeleteConfirmed = async (sid: string) => {
    setSessions((prev) => prev.filter((s) => s.session_id !== sid));
    try {
      const res = await mcpBridge.callTool<{ ok: boolean; error?: string; warning?: string }>(
        'review_delete_session',
        { session_id: sid }
      );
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
      showToast(res.removed ? 'Worktree removed' : res.error || 'Failed');
      setShowDiff(false);
      void loadDetail(sid, true);
    } catch (err) {
      showToast(String(err));
    }
  };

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
        data.processed.push(...result.processed);
        data.errors.push(...result.errors);
        data.skipped.push(...result.skipped);
        const done = new Set(data.processed);
        const remaining = cleanupData.sessions.filter(s => !done.has(s.session_id));
        setCleanupData({ ...data, sessions: remaining, count: remaining.length });
      }
      const summary = `${action}: ${data.processed.length}${data.skipped.length ? `, skipped ${data.skipped.length}` : ''}${data.errors.length ? `, errors ${data.errors.length}` : ''}`;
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
        setProjectFilter(res.project_dir || newProjectPath.trim());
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
            <Quota initial={quota} ready={ready} running={hasAnyRunning} finished={finished} settings={settings} empty={t(locale, 'quotaEmpty')} />
            <button
              type="button"
              class="btn-primary btn-xs"
              onClick={() => {
                if (!newPrompt.trim()) setNewWs(projectFilter || preferred || detail?.summary.project_dir || newWs);
                setShowNewSession(true);
              }}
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

      {(listError || detailError) && <div class="sync-banner">{[listError && '列表', detailError && '详情'].filter(Boolean).join(' / ')} · {t(locale, 'syncRetry')}</div>}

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
            onSelectSession={(sid) => selectSession(sid, true)}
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
                {(['delegated','local','failed'] as const).map((mode,i) =>
                  <button class={filterMode === mode ? 'pill active' : 'pill'} onClick={()=>setFilterMode(mode)}>
                    {['委派','本地','异常'][i]}
                  </button>)}
              </div>
              <div class="proj-bar">
                <select class="select-sm full" aria-label="会话排序" value={order} onChange={e=>setOrder(e.currentTarget.value)}>
                  <option value="project">按项目</option>
                  <option value="recent">最近更新</option>
                  <option value="status">按状态</option>
                </select>
                <button class="btn-ghost btn-xs" onClick={()=>organize()}>会话整理</button>
              </div>
              <div class="proj-bar">
                <select
                  class="select-sm full"
                  aria-label={t(locale, 'allProjects')}
                  value={projectFilter}
                  onChange={(e) => setProjectFilter((e.target as HTMLSelectElement).value)}
                >
                  <option value="">{t(locale, 'allProjects')}</option>
                  {Array.from(projectOptions, ([dir, name]) => (
                    <option key={dir} value={dir}>
                      {name}
                    </option>
                  ))}
                </select>
                {(preferred || detail?.summary.project_dir) && <button class="btn-ghost btn-xs"
                  title={preferred || detail?.summary.project_dir}
                  onClick={()=>setProjectFilter(projectFilter ? '' : preferred || detail?.summary.project_dir || '')}>
                  {projectFilter ? '清除' : '当前目录'}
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
            </div>

            <div class="session-list">
              {sessions.length === 0 && !loadingList ? (
                <div class="empty-list">
                  <p>{t(locale, 'noSessions')}</p>
                  <span class="muted small">{t(locale, 'noSessionsHint')}</span>
                </div>
              ) : (
                <SessionList sessions={sessions} pinned={pinned} order={order} selectedId={selectedId}
                  locale={locale} select={id=>selectSession(id,true)} />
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
                <p>{t(locale, 'selectSessionHint')}</p>
                <button type="button" class="btn-primary" onClick={() => setShowNewSession(true)}>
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
                        <span>{activity(detail.summary)}</span>
                        <span>{fmtRelTime(detail.summary.updated_at,locale)}</span>
                        {detail.summary.task_started_at && <span>开始于 {new Date(detail.summary.task_started_at).toLocaleString()}</span>}
                        <span class="mono truncate">{detail.summary.project_name}</span>
                        {detail.summary.git_branch && <span class="mono">@{detail.summary.git_branch}</span>}
                        {detail.summary.model && <span class="mono">{detail.summary.model}</span>}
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
                      }}>{pinned.has(detail.summary.session_id) ? '取消置顶' : '置顶'}</button>
                      <button class="btn-ghost btn-xs" disabled={!detailMatchesSelected} onClick={()=>organize(detail.summary.session_id)}>归属诊断</button>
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
                          disabled={!detailMatchesSelected}
                          onClick={handleCancelRun}
                        >
                          <IconStop /> {t(locale, 'cancelRun')}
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
                    <code>{detail.rollout_path}</code>
                  </details>
                  <ResultSummary detail={detail} copy={copyText} />
                  {/* Open Reading Turns Stream */}
                  <div class="turns-scroll" onClick={handleMarkdownClick}>
                    <div class="turns-inner">
                      {detail.turns[0]?.round_index > 1 && <button class="btn-ghost earlier" disabled={paging}
                        onClick={loadEarlier}>{t(locale, 'earlier')} · {detail.turns[0].round_index - 1}</button>}
                      {detail.turns.map((turn) => (
                        <TurnView
                          key={turn.turn_id}
                          turn={turn}
                          locale={locale}
                          baseDir={
                            turn.worktree_path ||
                            detail.summary.worktree_path ||
                            detail.summary.project_dir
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
                      <textarea
                        rows={2}
                        value={prompt}
                        placeholder={t(locale, 'composerPlaceholder')}
                        onInput={(e) => {
                          const val = (e.target as HTMLTextAreaElement).value;
                          setPrompt(val);
                          if (selectedIdRef.current) draftsRef.current[selectedIdRef.current] = val;
                        }}
                        onKeyDown={(e) => {
                          if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
                            e.preventDefault();
                            void handleSendFollowup();
                          }
                        }}
                      />
                      <div class="composer-bar">
                        <div class="composer-opts">
                          <select
                            class="select-xs"
                            aria-label="Model"
                            value={selectedModel}
                            onChange={(e) => {
                              const nextM = (e.target as HTMLSelectElement).value;
                              setSelectedModel(nextM);
                              setSelectedEffort('auto');
                            }}
                          >
                            <option value="">{t(locale, 'modelAuto')}</option>
                            {availableModels.map((m) => (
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
                            <option value="auto">{t(locale, 'effortAuto')}</option>
                            {getEffortsForModel(selectedModel).map((eff) => (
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
                          disabled={!detailMatchesSelected || sending || isSelectedRunning || !prompt.trim()}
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
          onPruneWorktrees={async () => {
            const res = await mcpBridge.callTool<{
              removed?: string[];
              skipped_running?: string[];
              errors?: string[];
            }>('review_prune_worktrees');
            const errSuffix = res.errors?.length ? `, errors: ${res.errors.length}` : '';
            showToast(`Removed ${res.removed?.length ?? 0} worktrees${errSuffix}`);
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

      {confirmDeleteId && (
        <ConfirmModal
          locale={locale}
          title={t(locale, 'delete')}
          message={t(locale, 'confirmDelete')}
          onCancel={() => setConfirmDeleteId(null)}
          onConfirm={async () => {
            const sid = confirmDeleteId;
            setConfirmDeleteId(null);
            await handleDeleteConfirmed(sid);
          }}
        />
      )}

      {showNewSession && (
        <div class="modal-backdrop" onClick={() => setShowNewSession(false)}>
          <div
            class="modal-panel"
            role="dialog"
            aria-modal="true"
            aria-labelledby="new-session-title"
            onClick={(e) => e.stopPropagation()}
          >
            <div class="modal-head">
              <h3 id="new-session-title">{t(locale, 'newSession')}</h3>
              <button
                type="button"
                class="btn-icon"
                aria-label={t(locale, 'close')}
                onClick={() => setShowNewSession(false)}
              >
                <IconClose />
              </button>
            </div>
            <div class="modal-body form-grid">
              <label class="field">
                <span>Workspace</span>
                <input
                  list="saved-projects"
                  value={newWs}
                  placeholder={t(locale, 'workspacePlaceholder')}
                  onInput={(e) => setNewWs((e.target as HTMLInputElement).value)}
                />
                <datalist id="saved-projects">
                  {Array.from(projectOptions, ([dir, name]) => (
                    <option key={dir} value={dir}>{name}</option>
                  ))}
                </datalist>
              </label>
              <label class="field">
                <span>Title</span>
                <input
                  value={newTitle}
                  placeholder={t(locale, 'titlePlaceholder')}
                  onInput={(e) => setNewTitle((e.target as HTMLInputElement).value)}
                />
              </label>
              <div class="filter-pills">
                {(['read-only', 'worktree', 'workspace-write'] as IsolationMode[]).map((m) => (
                  <button
                    key={m}
                    type="button"
                    class={`pill ${newMode === m ? 'active' : ''}`}
                    onClick={() => setNewMode(m)}
                  >
                    {m === 'read-only'
                      ? t(locale, 'modeReadOnly')
                      : m === 'worktree'
                        ? t(locale, 'modeWorktree')
                        : t(locale, 'modeWrite')}
                  </button>
                ))}
              </div>
              <div class="composer-opts">
                <select
                  class="select-xs"
                  aria-label="Model"
                  value={newModel}
                  onChange={(e) => {
                    setNewModel((e.target as HTMLSelectElement).value);
                    setNewEffort('auto');
                  }}
                >
                  <option value="">{t(locale, 'modelAuto')}</option>
                  {availableModels.map((m) => (
                    <option key={m.slug} value={m.slug}>{m.display_name || m.slug}</option>
                  ))}
                </select>
                <select
                  class="select-xs"
                  aria-label="Effort"
                  value={newEffort}
                  onChange={(e) => setNewEffort((e.target as HTMLSelectElement).value)}
                >
                  <option value="auto">{t(locale, 'effortAuto')}</option>
                  {getEffortsForModel(newModel).map((eff) => (
                    <option key={eff} value={eff}>{effortLabel(locale, eff)}</option>
                  ))}
                </select>
                <button
                  type="button"
                  class={`pill pill-xs ${newWebSearch ? 'active' : ''}`}
                  onClick={() => setNewWebSearch((v) => !v)}
                >
                  <IconGlobe /> {t(locale, 'webSearch')}
                </button>
              </div>
              <label class="field">
                <span>Prompt</span>
                <textarea
                  rows={5}
                  value={newPrompt}
                  placeholder={t(locale, 'newPromptPlaceholder')}
                  onInput={(e) => setNewPrompt((e.target as HTMLTextAreaElement).value)}
                />
              </label>
            </div>
            <div class="modal-foot">
              <button type="button" class="btn-ghost" onClick={() => setShowNewSession(false)}>
                {t(locale, 'cancel')}
              </button>
              <button
                type="button"
                class="btn-primary"
                disabled={sending || !newWs.trim() || !newPrompt.trim()}
                onClick={() => void handleCreateSession()}
              >
                <IconSend /> {t(locale, 'startReview')}
              </button>
            </div>
          </div>
        </div>
      )}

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

interface TurnViewProps {
  turn: TurnDetail;
  locale: Locale;
  baseDir: string;
  onOpenFile: (path: string) => void;
  onSendToAgy: (text: string) => void;
  onAttachContext: (text: string) => void;
  onCopy: (text: string) => void;
}

function TurnView({
  turn,
  locale,
  baseDir,
  onOpenFile,
  onSendToAgy,
  onAttachContext,
  onCopy,
}: TurnViewProps) {
  const [showReasoning, setShowReasoning] = useState(false);
  const [showCommands, setShowCommands] = useState(false);
  const [showCommentary, setShowCommentary] = useState(false);

  // Separate progress commentary from final review answer (fixes M12)
  const nonEmpty = turn.assistant_messages.filter((m) => m.text.trim());
  const commentaryBlocks = nonEmpty.filter((m) => m.phase === 'commentary');
  const finalBlocks = nonEmpty.filter((m) => m.phase !== 'commentary');
  const displayBlocks = finalBlocks.length > 0 ? finalBlocks : nonEmpty;
  const combinedFinal = displayBlocks.map((b) => b.text).join('\n\n');
  const findings = useMemo(() => extractReviewFindings(combinedFinal), [combinedFinal]);

  const resolveFile = (p: string) => {
    if (/^[a-zA-Z]:[\\/]/.test(p) || p.startsWith('/')) return p;
    return baseDir ? `${baseDir.replace(/[\\/]+$/, '')}/${p}` : p;
  };

  return (
    <article class="turn-section">
      <div class="turn-meta">
        <span class="turn-badge">{t(locale, 'round', { n: turn.round_index })}</span>
        <span class={`dot dot-${turn.status}`} />
        {turn.compacted && <span class="muted small">{locale.startsWith('zh') ? '上下文已压缩' : 'Context compacted'}</span>}
        {turn.model && <span class="muted mono small">{turn.model}</span>}
        {turn.effort && <span class="muted small">· {turn.effort}</span>}
        {turn.duration_ms ? (
          <span class="muted small tabular">· {(turn.duration_ms / 1000).toFixed(1)}s</span>
        ) : null}
        {findings.total > 0 && (
          <div class="findings-strip">
            {findings.p0 > 0 && <span class="sev-badge sev-p0">P0 {findings.p0}</span>}
            {findings.p1 > 0 && <span class="sev-badge sev-p1">P1 {findings.p1}</span>}
            {findings.p2 > 0 && <span class="sev-badge sev-p2">P2 {findings.p2}</span>}
          </div>
        )}
      </div>

      {turn.prompt && (
        <div class="user-bubble">
          <div class="user-bubble-text">{turn.prompt}</div>
        </div>
      )}

      {(turn.reasoning_summaries.length > 0 ||
        turn.commands.length > 0 ||
        (commentaryBlocks.length > 0 && finalBlocks.length > 0)) && (
        <div class="fold-bar">
          {turn.reasoning_summaries.length > 0 && (
            <button type="button" class="fold-chip" onClick={() => setShowReasoning((v) => !v)}>
              <IconChevron class={showReasoning ? 'rot-90' : ''} />
              <span>{t(locale, 'reasoning')} ({turn.reasoning_summaries.length})</span>
            </button>
          )}
          {commentaryBlocks.length > 0 && finalBlocks.length > 0 && (
            <button type="button" class="fold-chip" onClick={() => setShowCommentary((v) => !v)}>
              <IconChevron class={showCommentary ? 'rot-90' : ''} />
              <span>{t(locale, 'progressLog')} ({commentaryBlocks.length})</span>
            </button>
          )}
          {turn.commands.length > 0 && (
            <button type="button" class="fold-chip" onClick={() => setShowCommands((v) => !v)}>
              <IconTerminal />
              <span>{t(locale, 'commands')} ({turn.commands.length})</span>
            </button>
          )}
        </div>
      )}

      {showReasoning && turn.reasoning_summaries.length > 0 && (
        <div class="fold-body">
          {turn.reasoning_summaries.map((r, i) => (
            <p key={i} class="reasoning-line">{r}</p>
          ))}
        </div>
      )}

      {showCommentary && commentaryBlocks.length > 0 && (
        <div class="fold-body">
          {commentaryBlocks.map((blk) => (
            <MarkdownBlock key={blk.id} text={blk.text} />
          ))}
        </div>
      )}

      {showCommands && turn.commands.length > 0 && (
        <div class="fold-body">
          {turn.commands.map((c) => (
            <div key={c.id} class="cmd-item">
              <div class="cmd-top">
                <code class="cmd-str">{c.command}</code>
                <span class={`badge badge-${c.exit_code === 0 ? 'ok' : c.exit_code == null ? 'warning' : 'error'}`}>
                  {c.exit_code ?? c.status}
                </span>
              </div>
              {c.output_preview && <pre class="cmd-out">{c.output_preview}</pre>}
            </div>
          ))}
        </div>
      )}

      {turn.error_reason && <div class="error-banner">{turn.error_reason}</div>}

      <div class="assistant-prose">
        {displayBlocks.map((blk) => (
          <MarkdownBlock key={blk.id} text={blk.text} />
        ))}
      </div>

      {turn.changed_files.length > 0 && (
        <div class="changed-files">
          <span class="muted small">{t(locale, 'changedFiles')}:</span>
          {turn.changed_files.map((f) => (
            <button
              key={f.path}
              type="button"
              class="file-chip"
              onClick={() => onOpenFile(resolveFile(f.path))}
              title={t(locale, 'openInAgy')}
            >
              <IconFile />
              <span class="mono">{f.path}</span>
              <span class={`chg-${f.change_type}`}>{f.change_type[0]?.toUpperCase()}</span>
            </button>
          ))}
        </div>
      )}

      {combinedFinal && (
        <div class="turn-actions">
          <button type="button" class="btn-ghost btn-xs" onClick={() => onCopy(combinedFinal)}>
            <IconCopy /> {t(locale, 'copy')}
          </button>
          {mcpBridge.caps.canUpdateContext && (
            <button type="button" class="btn-ghost btn-xs" onClick={() => onAttachContext(combinedFinal)}>
              <IconPlus /> {t(locale, 'attachContext')}
            </button>
          )}
          {mcpBridge.caps.canMessage && (
            <button type="button" class="btn-accent btn-xs" onClick={() => onSendToAgy(combinedFinal)}>
              <IconSpark /> {t(locale, 'sendToAgy')}
            </button>
          )}
        </div>
      )}
    </article>
  );
}
