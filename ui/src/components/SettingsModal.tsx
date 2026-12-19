import { useEffect, useState } from 'preact/hooks';
import type { CleanupPayload, DoctorReport, ReviewSettings } from '../types';
import { t, type Locale } from '../i18n';
import { WorktreePreview } from './WorktreePreview';
import { ConfirmModal } from './ConfirmModal';
import { IconClose, IconRefresh, IconTrash } from './Icons';
import { ModelPicker, effortsFor } from './ModelPicker';

interface SettingsModalProps {
  onRefresh: () => Promise<void>;
  locale: Locale;
  settings: ReviewSettings;
  onSave: (patch: Partial<ReviewSettings>) => Promise<void>;
  onPruneWorktrees: (paths:string[]) => Promise<void>;
  onClose: () => void;
}

export function SettingsModal({ locale, settings, onRefresh, onSave, onPruneWorktrees, onClose }: SettingsModalProps) {
  const [routingMode, setRoutingMode] = useState(settings.routing_mode);
  const [uiLocale, setUiLocale] = useState(settings.ui_locale);
  const [defaultModel, setDefaultModel] = useState(settings.default_model);
  const [escalationModel, setEscalationModel] = useState(settings.escalation_model);
  const [effort, setEffort] = useState(settings.reasoning_effort);
  const [guardEnabled, setGuardEnabled] = useState(settings.quota_guardrail_enabled);
  const [guardPct, setGuardPct] = useState(settings.quota_guardrail_threshold_pct);
  const [desktop, setDesktop] = useState(settings.desktop_sync_enabled ?? true);
  const [weekly, setWeekly] = useState(settings.weekly_guardrail ?? false);
  const [warn5, setWarn5] = useState(settings.quota_warn_5h ?? 20);
  const [warn7, setWarn7] = useState(settings.quota_warn_7d ?? 20);
  const [guard7,setGuard7] = useState(settings.quota_guard_7d ?? settings.quota_warn_7d ?? 15);
  const [syncSqlite, setSyncSqlite] = useState(settings.sync_codex_desktop_sqlite);
  const [saving, setSaving] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [confirmPrune, setConfirmPrune] = useState(false);
  const zh = locale.startsWith('zh');
  const sections = zh ? ['常规','模型与路由','额度','项目','数据','关于'] :
    ['General','Models','Quota','Projects','Data','About'];
  const heading = (index:number) => <h4 class="settings-heading" id={'settings-section-'+index}>{sections[index]}</h4>;
  const [draftCount] = useState(()=>{
    try {return Object.keys(localStorage).filter(k=>/^review:(35|36):(pending|draft):/.test(k)).length;}
    catch {return null;}
  });

  const models = settings.available_models ?? [];

  const [refreshing, setRefreshing] = useState(false);
  const [upgrade, setUpgrade] = useState(settings.escalation_effort ?? settings.reasoning_effort);
  const valid = (model: string, value: string) => effortsFor(models, model).includes(value) ? value : 'auto';
  const refresh = async () => {
    setRefreshing(true);
    setErrorMsg(null);
    try { await onRefresh(); }
    catch (err) { setErrorMsg(String(err)); }
    finally { setRefreshing(false); }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !confirmPrune && !saving) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [confirmPrune, saving, onClose]);

  const handleSave = async () => {
    setSaving(true);
    setErrorMsg(null);
    try {
      if ([guardPct, guard7, warn5, warn7].some(n=>!Number.isInteger(n)||n<5||n>90))
        throw new Error(t(locale,'invalidQuota'));
      await onSave({
        routing_mode: routingMode,
        ui_locale: uiLocale,
        default_model: defaultModel,
        escalation_model: escalationModel,
        reasoning_effort: valid(defaultModel, effort),
        escalation_effort: valid(escalationModel, upgrade),
        quota_guardrail_enabled: guardEnabled,
        quota_guardrail_threshold_pct: Number(guardPct) || 15,
        desktop_sync_enabled: desktop,
        weekly_guardrail: weekly,
        quota_warn_5h: warn5,
        quota_warn_7d: warn7,
        quota_guard_7d: guard7,
        sync_codex_desktop_sqlite: syncSqlite,
      });
      onClose();
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div class="modal-backdrop" onClick={() => !saving && onClose()}>
      <div
        class="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div class="modal-head">
          <h3 id="settings-modal-title">{t(locale, 'settingsTitle')}</h3>
          <button type="button" class="btn-icon" aria-label={t(locale, 'close')} onClick={onClose}>
            <IconClose />
          </button>
        </div>
        <nav class="settings-nav">
          {sections.map((name,index)=><button class="btn-ghost btn-xs" type="button" key={name}
            onClick={()=>document.getElementById('settings-section-'+index)?.scrollIntoView({block:'start'})}>{name}</button>)}
        </nav>
        <div class="modal-body form-grid">
          {heading(0)}
          {errorMsg && <div class="error-banner">{errorMsg}</div>}

          <label class="field">
            <span>{t(locale, 'uiLocale')}</span>
            <select value={uiLocale} onChange={(e) => setUiLocale((e.target as HTMLSelectElement).value)}>
              <option value="auto">{t(locale, 'auto')}</option>
              <option value="zh-CN">简体中文</option>
              <option value="zh-TW">繁體中文</option>
              <option value="en">English</option>
              <option value="ja">日本語</option>
            </select>
          </label>

          {heading(1)}
          <label class="field">
            <span>{t(locale, 'routingMode')}</span>
            <select value={routingMode} onChange={(e) => setRoutingMode((e.target as HTMLSelectElement).value)}>
              <option value="silent_low_cost">{t(locale, 'costMode')}</option>
              <option value="ask">{t(locale, 'askMode')}</option>
              <option value="silent_best">{t(locale, 'bestMode')}</option>
            </select>
          </label>

          <div class="model-tools">
            <button type="button" class="btn-ghost" disabled={refreshing || saving} onClick={refresh}>
              <IconRefresh class={refreshing ? 'spin' : ''} /> {t(locale, 'refreshModels')} ({models.length})
            </button>
            {!models.length && <span class="muted small">{t(locale, 'noModels')}</span>}
          </div>
          <ModelPicker locale={locale} models={models} label={t(locale, 'defaultModel')}
            depthLabel={t(locale, 'defaultEffort')} model={defaultModel} onModel={setDefaultModel}
            effort={valid(defaultModel, effort)} onEffort={setEffort} />
          <ModelPicker locale={locale} models={models} label={t(locale, 'escalationModel')}
            depthLabel={t(locale, 'upgradeDepth')} model={escalationModel} onModel={setEscalationModel}
            effort={valid(escalationModel, upgrade)} onEffort={setUpgrade} />

          {heading(2)}
          <label class="field-row">
            <input
              type="checkbox"
              checked={guardEnabled}
              onChange={(e) => setGuardEnabled((e.target as HTMLInputElement).checked)}
            />
            <span>{t(locale, 'quotaGuardrail')}</span>
          </label>

          {guardEnabled && (
            <label class="field">
              <span>{t(locale, 'quotaThreshold')}</span>
              <input
                type="number"
                min={5}
                max={90}
                value={guardPct}
                onInput={(e) => setGuardPct(Number((e.target as HTMLInputElement).value))}
              />
            </label>
          )}

          <label class="field">{t(locale,'warn5')}
            <input type="number" min={5} max={90} value={warn5} onInput={e=>setWarn5(Number(e.currentTarget.value))}/>
          </label>
          <label class="field">{t(locale,'warn7')}
            <input type="number" min={5} max={90} value={warn7} onInput={e=>setWarn7(Number(e.currentTarget.value))}/>
          </label>
          <label class="field-row">
            <input type="checkbox" checked={weekly} onChange={e=>setWeekly(e.currentTarget.checked)}/>
            {t(locale,'weekly')}
          </label>
          {weekly && <label class="field">{t(locale,'guard7')}
            <input type="number" min={5} max={90} value={guard7} onInput={e=>setGuard7(Number(e.currentTarget.value))}/>
          </label>}
          {heading(3)}
          <label class="field-row">
            <input type="checkbox" checked={desktop} onChange={e=>setDesktop(e.currentTarget.checked)}/>
            {t(locale,'syncProject')}
          </label>
          <label class="field-row">
            <input
              type="checkbox"
              checked={syncSqlite}
              onChange={(e) => setSyncSqlite((e.target as HTMLInputElement).checked)}
            />
            <span>{t(locale, 'syncSqlite')}</span>
          </label>

          {heading(4)}
          <div class="small muted">{zh?'本地草稿及待核对消息':'Local drafts and pending messages'} · {draftCount??'—'}</div>
          <div class="small muted">{zh?'草稿以明文保存在本机，可在会话输入区清除。需要重建单条索引时，打开会话的「读取诊断」。':'Drafts use local plain text storage. Clear them in the composer. Rebuild individual indexes in reading diagnostics.'}</div>
          <div class="field-row-between">
            <button type="button" class="btn-danger-ghost btn-xs" onClick={() => setConfirmPrune(true)}>
              <IconTrash /> {t(locale, 'pruneWorktrees')}
            </button>
          </div>
          {heading(5)}
          <div class="small muted">Codex Review · 0.3.6</div>
          <div class="small muted">{zh?'在主面板右上角打开环境诊断，检查 Codex CLI、账户和工作目录。':'Use diagnostics in the main toolbar to check the CLI, account and workspace.'}</div>
        </div>
        <div class="modal-foot">
          <button type="button" class="btn-ghost" onClick={onClose}>{t(locale, 'cancel')}</button>
          <button type="button" class="btn-primary" disabled={saving || refreshing} onClick={handleSave}>
            {t(locale, 'save')}
          </button>
        </div>
      </div>

      {confirmPrune && <WorktreePreview locale={locale} close={()=>setConfirmPrune(false)} execute={onPruneWorktrees}/>}
    </div>
  );
}

interface DoctorModalProps {
  locale: Locale;
  report: DoctorReport | null;
  loading: boolean;
  onRefresh: () => void;
  onClose: () => void;
}

export function DoctorModal({ locale, report, loading, onRefresh, onClose }: DoctorModalProps) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div class="modal-backdrop" onClick={onClose}>
      <div
        class="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="doctor-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div class="modal-head">
          <h3 id="doctor-modal-title">{t(locale, 'doctorTitle')}</h3>
          <div class="modal-head-actions">
            <button
              type="button"
              class="btn-icon"
              aria-label={t(locale, 'refresh')}
              onClick={onRefresh}
              disabled={loading}
            >
              <IconRefresh class={loading ? 'spin' : ''} />
            </button>
            <button type="button" class="btn-icon" aria-label={t(locale, 'close')} onClick={onClose}>
              <IconClose />
            </button>
          </div>
        </div>
        <div class="modal-body">
          {loading && !report ? (
            <div class="ov-empty"><div class="spinner" /></div>
          ) : (
            <div class="doctor-list">
              {(report?.checks ?? []).map((c) => (
                <div key={c.id} class={`doctor-item doctor-${c.status}`}>
                  <div class="doctor-top">
                    <span class={`badge badge-${c.status}`}>{c.status.toUpperCase()}</span>
                    <strong>{c.id}</strong>
                    <span class="muted">{c.summary}</span>
                  </div>
                  <div class="doctor-detail mono">{c.detail}</div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

interface CleanupModalProps {
  locale: Locale;
  data: CleanupPayload | null;
  loading: boolean;
  onAction: (action: 'archive' | 'delete', sessionIds: string[]) => Promise<void>;
  onClose: () => void;
}

export function CleanupModal({ locale, data, loading, onAction, onClose }: CleanupModalProps) {
  const [confirmDelete, setConfirmDelete] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !confirmDelete && !loading) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [confirmDelete, loading, onClose]);

  const [selected, select] = useState<Set<string>>(new Set());
  const ids = (data?.sessions ?? []).map(s => s.session_id);
  const previewIds = ids.filter(id => selected.has(id));

  return (
    <div class="modal-backdrop" onClick={() => !loading && onClose()}>
      <div
        class="modal-panel"
        role="dialog"
        aria-modal="true"
        aria-labelledby="cleanup-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div class="modal-head">
          <h3 id="cleanup-modal-title">{t(locale, 'cleanupTitle')} ({data?.count ?? 0})</h3>
          <button type="button" class="btn-icon" aria-label={t(locale, 'close')} onClick={onClose}>
            <IconClose />
          </button>
        </div>
        <div class="modal-body">
          {data?.errors && data.errors.length > 0 && (
            <div class="error-banner">{data.errors.join('\n')}</div>
          )}
          {loading && !data ? (
            <div class="ov-empty"><div class="spinner" /></div>
          ) : !data || data.sessions.length === 0 ? (
            <div class="ov-empty muted">{t(locale, 'cleanupEmpty')}</div>
          ) : (
            <div class="cleanup-list">
              <label><input type="checkbox" disabled={loading} checked={previewIds.length === ids.length}
                onChange={e => select(new Set(e.currentTarget.checked ? ids : []))} /> 全选 · 已选 {previewIds.length}</label>
              {data.sessions.map((s) => (
                <label key={s.session_id} class="cleanup-item">
                  <input type="checkbox" checked={selected.has(s.session_id)} disabled={loading}
                    onChange={() => {
                      const next = new Set(selected);
                      if (next.has(s.session_id)) next.delete(s.session_id); else next.add(s.session_id);
                      select(next);
                    }} />
                  <div class="truncate">{s.title || s.session_id}</div>
                  <div class="muted small">{s.project_name || ''} · {s.reason || ''}</div>
                </label>
              ))}
            </div>
          )}
        </div>
        {data && data.sessions.length > 0 && (
          <div class="modal-foot">
            <button
              type="button"
              class="btn-ghost"
              disabled={loading || !previewIds.length}
              onClick={() => void onAction('archive', previewIds)}
            >
              归档所选
            </button>
            <button
              type="button"
              class="btn-danger"
              disabled={loading || !previewIds.length}
              onClick={() => setConfirmDelete(true)}
            >
              删除所选
            </button>
          </div>
        )}
      </div>

      {confirmDelete && (
        <ConfirmModal
          locale={locale}
          title="删除所选"
          message={t(locale, 'confirmCleanupDelete', { n: previewIds.length })}
          busy={loading}
          onCancel={() => setConfirmDelete(false)}
          onConfirm={async () => {
            await onAction('delete', previewIds);
            setConfirmDelete(false);
          }}
        />
      )}
    </div>
  );
}
