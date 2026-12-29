import type { SessionSummary, TurnDetail } from "./types";

const graphemes = typeof Intl.Segmenter === "function"
  ? new Intl.Segmenter(undefined, { granularity: "grapheme" })
  : null;

export function clipText(text: string, limit: number, suffix = "…"): string {
  if (text.length <= limit) return text;
  let count = 0;
  let end = 0;
  for (const part of graphemes?.segment(text) ?? text) {
    if (count++ === limit) return text.slice(0, end) + suffix;
    end += typeof part === "string" ? part.length : part.segment.length;
  }
  return text;
}

export function activity(s: SessionSummary, now = Date.now(), locale="zh-CN"): string {
  const phase = s.activity || s.status;
  if (!locale.startsWith("zh")) {
    const info:Record<string,string>={waiting:"Waiting for input",writer_wait:"Waiting to resume",unknown:"Check status",cancelling:"Stopping",
      desktop_sending:"Sending to Codex Desktop",desktop_queued:"Queued in Codex Desktop",
      desktop_running:"Running in Codex Desktop",desktop_pending:"Check Codex Desktop",
      awaiting_confirmation:"Awaiting confirmation",
      stop_failed:"Stop failed",failed:"Failed",cancelled:"Cancelled",aborted:"Interrupted",idle:"Idle",
      completed:"Completed",running:"Running",command:"Executing",starting:"Starting",queued:"Queued"};
    return info[phase]||phase;
  }
  const elapsed = now - Date.parse(s.updated_at || "");
  if (["waiting", "running", "command", "queued", "starting"].includes(phase) && elapsed >= 600_000)
    return phase === "waiting" ? "等待输入" : "长时间无输出";
  switch (phase) {
    case "cancelling": return "正在停止";
    case "stop_failed": return "停止失败";
    case "unknown": return "状态待确认";
    case "queued": return "排队中";
    case "starting": return "启动中";
    case "waiting": return "等待输入";
    case "writer_wait": return "等待会话释放";
    case "desktop_sending": return "正在提交到 Codex 桌面端";
    case "desktop_queued": return "Codex 桌面端排队中";
    case "desktop_running": return "Codex 桌面端复审中";
    case "desktop_pending": return "桌面复审待核对";
    case "awaiting_confirmation": return "等待确认";
    case "command": return "等待命令返回";
    case "running": return "运行中";
    case "failed": return "执行失败";
    case "cancelled": return "已取消";
    case "aborted": return "已中断";
    case "completed": return "已完成";
    case "idle": return "空闲";
    default: return "状态未知";
  }
}

export function profileComparison(turn: TurnDetail, locale: string) {
  if (turn.error_code !== "desktop_profile_mismatch") return null;
  // Older drafts recorded the desktop selection only in the preflight message.
  // Never substitute today's defaults for either side of a historical comparison.
  const legacy = turn.error_reason?.match(/Codex 桌面会话为 ([^\s，。]+) \/ ([^\s，。]+)。/);
  const desktopModel = turn.desktop_model || legacy?.[1];
  const desktopEffort = turn.desktop_reasoning_effort || legacy?.[2];
  if (!desktopModel || !desktopEffort || !turn.model || !turn.effort) return null;
  const modelDiff = turn.model !== desktopModel;
  const effortDiff = turn.effort !== desktopEffort;
  if (!modelDiff && !effortDiff) return null;
  const zh = locale.startsWith("zh");
  const reason = modelDiff && effortDiff
    ? (zh ? "模型和推理强度不一致" : "Model and reasoning effort differ")
    : modelDiff ? (zh ? "模型不一致" : "Model differs")
    : (zh ? "推理强度不一致" : "Reasoning effort differs");
  return { desktopModel, desktopEffort, modelDiff, effortDiff, reason };
}

export function readSet(name: string): Set<string> {
  try {
    const values = JSON.parse(localStorage.getItem("review." + name) || "[]");
    if (Array.isArray(values)) return new Set(values.filter(x => typeof x === "string"));
  } catch { /* Some embedded hosts provide session-only storage. */ }
  return new Set();
}

export function saveSet(name: string, values: Set<string>): void {
  try { localStorage.setItem("review." + name, JSON.stringify([...values])); } catch { /* Keep in memory. */ }
}

export function orderSessions(items: SessionSummary[], pinned: Set<string>, order: string): SessionSummary[] {
  return [...items].sort((a,b) => {
    const pin = Number(pinned.has(b.session_id)) - Number(pinned.has(a.session_id));
    if (pin) return pin;
    if (order === "status") {
      const active = Number(b.status === "running") - Number(a.status === "running");
      if (active) return active;
      const diff = activity(a).localeCompare(activity(b));
      if (diff) return diff;
    }
    return (Date.parse(b.updated_at || "") || 0) - (Date.parse(a.updated_at || "") || 0);
  });
}

export function sessionSource(s: SessionSummary) {
  if (s.mixed) return 'Codex + Review';
  const origin = s.originator || '';
  const label = /desktop/i.test(origin) ? 'Desktop' : /cli/i.test(origin) ? 'CLI' : origin || 'Codex';
  return s.is_delegated ? (/desktop/i.test(origin) ? 'Desktop + Review' : 'Review') : label;
}
