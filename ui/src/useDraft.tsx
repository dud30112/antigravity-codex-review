import { useEffect, useMemo, useState } from 'preact/hooks';
import { blankDraft, draft, type DraftData } from './drafts';
import type { Locale } from './i18n';

// Keep both versions until the user chooses. Switching sessions must not discard an unresolved edit.
const conflicts = new Map<string, DraftData>();

export function useDraft(id: string, pending = false) {
  const [, redraw] = useState(0);
  const state = useMemo(() => {
    const slot = draft(id, pending);
    return { slot, data: conflicts.get(slot.key) ?? slot.get() };
  }, [id, pending]);
  const { slot } = state;
  function update(data: DraftData) {
    state.data = data;
    conflicts.delete(slot.key);
    redraw(n => n + 1);
  }
  function check(storageEvent = false) {
    if (!storageEvent && slot.volatile()) return true;
    const remote = slot.remote();
    if (!remote || JSON.stringify(remote) === JSON.stringify(state.data)) return true;
    if (pending && !slot.volatile() && (!remote.text || !state.data.text)) {
      update(remote);
    } else if (state.data.text || state.data.title || slot.volatile()) {
      conflicts.set(slot.key, state.data);
      redraw(n => n + 1);
    } else update(remote);
    return false;
  }
  useEffect(() => {
    function onStorage(e: StorageEvent) {
      if (!e.key || e.key === slot.key || e.key === slot.legacy) check(true);
    }
    function onReceipt(e: Event) {
      if (pending && (e as CustomEvent).detail === slot.key) update(slot.get());
    }
    window.addEventListener('storage', onStorage);
    window.addEventListener('review-receipt', onReceipt);
    return () => {
      window.removeEventListener('storage', onStorage);
      window.removeEventListener('review-receipt', onReceipt);
    };
  }, [state]);
  function save(data: DraftData) {
    slot.save(data);
    update(data);
    // A send may resolve after this user left the conversation and opened it again.
    if (pending) window.dispatchEvent(new CustomEvent('review-receipt', {detail:slot.key}));
  }
  return {
    data: state.data, save, check, volatile: slot.volatile(), conflict: conflicts.has(slot.key),
    clear: () => save(blankDraft()),
    reload: () => update(slot.adopt()),
    keep: () => save(state.data),
  };
}

export function forgetConflict(id: string) {
  for (const pending of [true, false]) conflicts.delete(draft(id, pending).key);
}

export function DraftNotice({ locale, record }: { locale: Locale; record: ReturnType<typeof useDraft> }) {
  const zh = locale.startsWith('zh');
  if (record.conflict) return <div class="sync-banner draft-conflict">
    <span>{zh ? '另一窗口已修改或清除草稿' : 'Draft edited or cleared in another panel'}</span>
    <button class="btn-ghost btn-xs" onClick={record.keep}>{zh ? '保留本页' : 'Keep mine'}</button>
    <button class="btn-ghost btn-xs" onClick={record.reload}>{zh ? '采用另一窗口' : 'Use other panel'}</button>
  </div>;
  if (record.volatile) return <small role="status" class="draft-warning">
    {zh ? '本地保存失败，最新内容仅在本面板保留' : 'Storage unavailable. Latest edit kept in this panel only.'}
  </small>;
  return null;
}
