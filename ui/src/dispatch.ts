export interface DispatchResult {
  started: boolean;
  run_id?: string;
  session_id?: string;
  warning?: string;
  error?: string;
  busy?: boolean;
  workspace_busy?: boolean;
  uncertain?: boolean;
}

export function requestId() {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  return Array.from(bytes, (b, i) => ([4, 6, 8, 10].includes(i) ? '-' : '') + b.toString(16).padStart(2,'0')).join('');
}

// A timed-out request might have started. Look up the receipt, never launch again automatically.
export async function dispatch(
  bridge: { callTool<T>(name: string, args: Record<string, unknown>): Promise<T> },
  name: 'review_create_session' | 'review_send_followup',
  args: Record<string, unknown>,
  id: string,
): Promise<DispatchResult> {
  try {
    const result = await bridge.callTool<DispatchResult>(name, { ...args, request_id: id });
    if (typeof result.started === 'boolean') return result;
  } catch { /* Query by key before presenting the retry option. */ }
  try {
    const status = await bridge.callTool<DispatchResult>('review_request_status', { request_id: id });
    if (status.started) return status;
  } catch { /* Retain the id and text for explicit recovery. */ }
  return { started: false, uncertain: true };
}

export function dispatchError(result: DispatchResult, zh: boolean) {
  if (result.uncertain) return zh ? '未收到发送回执，请先核对会话再重试' : 'No receipt. Check the conversation before retrying.';
  if (result.workspace_busy) return zh ? '此目录已有写入任务，待空闲后重试' : 'Another task is writing here. Retry when idle.';
  return result.error || (zh ? '发送失败' : 'Could not start the task');
}
