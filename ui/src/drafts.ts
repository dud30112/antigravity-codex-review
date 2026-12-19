// Each record owns its text, the snapshot it was written against and any unconfirmed request.
export interface DraftData {
  text: string;
  revision: string;
  round?: number;
  savedAt?: number;
  title?: string;
  requestId?: string;
}
export const blankDraft = (): DraftData => ({ text: '', revision: '' });
export const needsReview = (data: DraftData, revision: string) =>
  !!data.text.trim() && !!revision && data.revision !== revision;

const memory = new Map<string, DraftData>();
const unsaved = new Set<string>();

export function draft(id: string, pending = false) {
  const suffix = (pending ? 'pending:' : 'draft:') + id;
  const key = 'review:36:' + suffix;
  const legacy = 'review:35:' + suffix;
  function remote(): DraftData | undefined {
    try {
      const raw = localStorage.getItem(key);
      if (!raw) return { ...blankDraft(), text: localStorage.getItem(legacy) ?? '' };
      const item = JSON.parse(raw);
      if (typeof item?.text === 'string' && typeof item.revision === 'string') return item;
    } catch { /* Storage can be unavailable in embedded panels. */ }
  }
  function get(): DraftData {
    if (!unsaved.has(key)) {
      const saved = remote();
      if (saved) {
        if (saved.text || saved.title) memory.set(key, saved);
        else memory.delete(key);
        return saved;
      }
    }
    return memory.get(key) ?? blankDraft();
  }
  function save(data: DraftData): boolean {
    const empty = !data.text && !data.title;
    if (empty) memory.delete(key);
    else memory.set(key, data);
    try {
      if (!empty) localStorage.setItem(key, JSON.stringify(data));
      localStorage.removeItem(legacy);
      if (empty) localStorage.removeItem(key);
      unsaved.delete(key);
      return true;
    } catch {
      unsaved.add(key); // A successful read can still return an old value after a quota error.
      return false;
    }
  }
  return {
    key, legacy, get, remote, save,
    volatile: () => unsaved.has(key),
    adopt() { unsaved.delete(key); return get(); },
    read() { return get().text; },
    write(text: string, revision = '') { return save({text, revision}); },
  };
}

export function clearDrafts(id: string) {
  draft(id).write('');
  draft(id, true).write('');
}

export function migrateDrafts(oldId: string, id: string) {
  for (const pending of [false, true]) {
    const from = draft(oldId, pending), to = draft(id, pending);
    const data = from.get();
    if (data.text && !to.read() && to.save(data)) from.write('');
  }
}
