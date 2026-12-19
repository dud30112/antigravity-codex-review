// Independent of the session list: a slow detail request must not delay quota.
export class QuotaPoller {
  private timer?: ReturnType<typeof setTimeout>;
  private confirmation?: ReturnType<typeof setTimeout>;
  private running = false;
  private visible = false;
  private lastStart = -Infinity;
  private pending = false;
  private failures = 0;
  private rerun = false;
  private readonly load: (force: boolean) => Promise<boolean | void>;

  constructor(load: (force: boolean) => Promise<boolean | void>) {
    this.load = load;
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    if (!visible) { clearTimeout(this.timer); clearTimeout(this.confirmation); }
    else this.wake();
  }

  wake(): void {
    // Visibility, focus and host activation can arrive together.
    if (Date.now() - this.lastStart >= 1000) void this.refresh();
    else this.schedule();
  }

  activity(running: boolean, finished: boolean): void {
    const changed = this.running !== running;
    this.running = running;
    if (finished && this.visible) {
      clearTimeout(this.confirmation);
      this.confirmation=setTimeout(()=>void this.refresh(true),5000);
      if (this.pending) this.rerun = true;
      else void this.refresh(true);
    } else if (changed) this.schedule();
  }

  private schedule(): void {
    clearTimeout(this.timer);
    if (!this.visible || this.pending) return;
    const due = this.failures
      ? Date.now() + [5000, 15000, 30000, 60000][Math.min(this.failures - 1, 3)]
      : this.lastStart + (this.running ? 15_000 : 60_000);
    this.timer = setTimeout(() => void this.refresh(), Math.max(0, due - Date.now()));
  }

  async refresh(force = false): Promise<void> {
    if (!this.visible) return;
    if (this.pending) {
      if (force) this.rerun = true;
      return;
    }
    clearTimeout(this.timer);
    this.pending = true;
    this.lastStart = Date.now();
    try {
      this.failures = (await this.load(force)) === false ? this.failures + 1 : 0;
    } catch {
      this.failures++;
    } finally {
      this.pending = false;
      if (this.rerun) {
        this.rerun = false;
        void this.refresh(true);
      } else this.schedule();
    }
  }
}


export function quotaPeriod(minutes: number | null | undefined, primary: boolean): string {
  if (!minutes || minutes < 0) return primary ? "5h" : "7d";
  if (minutes % 1440 === 0) return (minutes / 1440) + "d";
  if (minutes % 60 === 0) return (minutes / 60) + "h";
  return minutes + "m";
}
