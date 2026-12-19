// Storage may be blocked by the host. Keep a per-window fallback.
const memory = new Map<string,string>();
export function draft(id:string, pending=false) {
  const key='review:35:'+(pending?'pending:':'draft:')+id;
  return {
    read() {
      try { return localStorage.getItem(key) ?? memory.get(key) ?? ''; }
      catch { return memory.get(key) ?? ''; }
    },
    write(value:string) {
      memory.set(key,value);
      try {
        if (value) localStorage.setItem(key,value);
        else localStorage.removeItem(key);
      } catch { /* Keep the in-memory copy. */ }
    },
  };
}
