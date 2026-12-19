import { useEffect, useRef, useState } from 'preact/hooks';
import type { IsolationMode, ModelCatalogEntry, ReviewSettings } from '../types';
import { t, type Locale } from '../i18n';
import { draft } from '../drafts';
import { projectKey } from '../projects';
import { useDraft, DraftNotice } from '../useDraft';
import { dispatch, dispatchError, requestId } from '../dispatch';
import { mcpBridge } from '../mcp';
import { IconClose, IconGlobe, IconSend } from './Icons';
import { effortLabel, effortsFor } from './ModelPicker';
import { RouteHint } from './RouteHint';
import { WorkspaceReminder } from './WorkspaceReminder';

export interface NewTask {
  workspace: string;
  replay?: string;
}
interface Props {
  locale: Locale;
  task: NewTask;
  settings: ReviewSettings | null;
  modelOptions: ModelCatalogEntry[];
  visibleProjects: [string, string][];
  onClose: () => void;
  onStarted: (id: string, dir: string, warning?: string) => void;
}

export function NewSessionDialog({ locale, task, settings, modelOptions, visibleProjects, onClose, onStarted }: Props) {
  const zh = locale.startsWith('zh');
  const [newWs, setNewWs] = useState(task.workspace);
  const [newMode, setNewMode] = useState<IsolationMode>('read-only');
  const [tier, setTier] = useState('standard');
  const [newModel, setNewModel] = useState('');
  const [newEffort, setNewEffort] = useState('auto');
  const [newWebSearch, setNewWebSearch] = useState(false);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [occupied, setOccupied] = useState(false);
  const busy = useRef(false);
  const key = 'project:' + projectKey(newWs.trim());
  const record = useDraft(key);
  const {text: newPrompt, title: newTitle = ''} = record.data;
  const [replay, setReplay] = useState(task.replay);
  function edit(text: string, title: string) {
    record.save({ text, title, revision:'', savedAt: Date.now() });
    setError('');
  }
  useEffect(() => {
    if (task.replay && !newPrompt && !record.conflict) {
      edit(task.replay, newTitle);
      setReplay(undefined);
    }
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape' && !busy.current) onClose(); };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, []);
  const close = () => { if (!busy.current) onClose(); };
  const getEffortsForModel = (slug: string) => effortsFor(modelOptions, slug).filter(e => e !== 'auto');
  const blocked = sending || record.conflict || !newWs.trim();
  const handleCreateSession = async () => {
    if (busy.current || blocked || !newPrompt.trim() || !record.check()) return;
    busy.current = true;
    setSending(true);
    setOccupied(false);
    setError('');
    const id = record.data.requestId || requestId();
    record.save({ ...record.data, requestId: id });
    try {
      const res = await dispatch(mcpBridge, 'review_create_session', {
        workspace_dir: newWs.trim(),
        prompt: newPrompt.trim(), title: newTitle.trim(),
        mode: newMode, task_tier: tier,
        web_search: newWebSearch,
        model: newModel || undefined,
        reasoning_effort: newEffort !== 'auto' ? newEffort : undefined,
      }, id);
      if (!res.started) {
        if (res.workspace_busy) setOccupied(true);
        else setError(dispatchError(res, zh));
        if (!res.uncertain && draft(key).get().requestId === id) record.save({ text:newPrompt, title:newTitle, revision:'' });
        return;
      }
      if (draft(key).get().requestId === id) record.clear();
      onStarted(res.session_id || res.run_id || '', newWs.trim(), res.warning);
    } finally {
      busy.current = false;
      setSending(false);
    }
  };
  return (
    <div class="modal-backdrop" onClick={close}>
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
            onClick={close}
          >
            <IconClose />
          </button>
        </div>
        <div class="modal-body form-grid" inert={sending}>
          <label class="field">
            <span>{zh ? '工作目录' : 'Workspace'}</span>
            <input
              list="saved-projects" disabled={sending}
              value={newWs}
              placeholder={t(locale, 'workspacePlaceholder')}
              onInput={e => {
                const next = e.currentTarget.value;
                if (projectKey(newWs.trim()) !== projectKey(next.trim())) {
                  setNewMode('read-only');
                  setNewWebSearch(false);
                }
                setNewWs(next);
                setOccupied(false);
                setError('');
              }}
            />
            <datalist id="saved-projects">
              {visibleProjects.map(([dir, name]) => (
                <option key={dir} value={dir}>{name}</option>
              ))}
            </datalist>
          </label>
          <label class="field">
            <span>{zh ? '标题' : 'Title'}</span>
            <input
              disabled={blocked} value={newTitle}
              placeholder={t(locale, 'titlePlaceholder')}
              onInput={(e) => edit(newPrompt, e.currentTarget.value)}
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
          <RouteHint locale={locale} settings={settings} model={newModel} effort={newEffort} mode={newMode} tier={tier}
            choose={(model,effort)=>{setNewModel(model);setNewEffort(effort)}}/>
          <div class="composer-opts">
            <select class="select-xs" value={tier} onChange={e=>setTier(e.currentTarget.value)}>
              {['light','standard','complex'].map((v,i)=><option value={v}>{locale.startsWith('zh')?['轻量','标准','复杂'][i]:v}</option>)}
            </select>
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
              {modelOptions.map((m) => (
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
            <span>{zh ? '任务内容' : 'Prompt'}</span>
            <textarea
              rows={5}
              disabled={blocked} value={newPrompt}
              placeholder={t(locale, 'newPromptPlaceholder')}
              onInput={(e) => edit(e.currentTarget.value, newTitle)}
            />
          </label>
          {replay && <button class="btn-ghost" disabled={blocked} onClick={() => {
            edit([newPrompt,replay].filter(Boolean).join('\n\n'), newTitle);
            setReplay(undefined);
          }}>{zh ? '将原提示词追加到此项目草稿' : 'Append original prompt to this project draft'}</button>}
          <DraftNotice locale={locale} record={record}/>
          {occupied && <WorkspaceReminder workspace={newWs.trim()} locale={locale}/>}
          {error && <div class="error-banner" role="alert">{error}</div>}
          {!error && record.data.requestId && !sending && <small class="draft-warning">
            {zh ? '上次未收到回执，请先检查会话列表' : 'Previous receipt missing. Check sessions first.'}
          </small>}
        </div>
        <div class="modal-foot">
          <button type="button" class="btn-ghost" onClick={close}>
            {t(locale, 'cancel')}
          </button>
          <button
            type="button"
            class="btn-primary"
            disabled={blocked || !newPrompt.trim()}
            onClick={() => void handleCreateSession()}
          >
            <IconSend /> {t(locale, 'startReview')}
          </button>
        </div>
      </div>
    </div>
  );
}
