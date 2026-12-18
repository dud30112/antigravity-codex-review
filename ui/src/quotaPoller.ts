// Independent of the session list: a slow detail request must not delay quota.
export class QuotaPoller {
  private timer?: ReturnType<typeof setTimeout>;
  private running = false;
  private visible = false;
  private lastStart = -Infinity;
  private pending = false;
  private rerun = false;
  private readonly load: () => Promise<void>;

  constructor(load: () => Promise<void>) {
    this.load = load;
  }

  setVisible(visible: boolean): void {
    this.visible = visible;
    if (!visible) clearTimeout(this.timer);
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
      if (this.pending) this.rerun = true;
      else void this.refresh();
    } else if (changed) this.schedule();
  }

  private schedule(): void {
    clearTimeout(this.timer);
    if (!this.visible || this.pending) return;
    const due = this.lastStart + (this.running ? 15_000 : 60_000);
    this.timer = setTimeout(() => void this.refresh(), Math.max(0, due - Date.now()));
  }

  async refresh(): Promise<void> {
    if (!this.visible || this.pending) return;
    clearTimeout(this.timer);
    this.pending = true;
    this.lastStart = Date.now();
    try {
      await this.load();
    } finally {
      this.pending = false;
      if (this.rerun) {
        this.rerun = false;
        void this.refresh();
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
