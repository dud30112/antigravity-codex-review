import { useEffect, useState } from 'preact/hooks';
import type { Locale } from '../i18n';
import { mcpBridge } from '../mcp';

export function WorkspaceReminder({ workspace, locale }: { workspace: string; locale: Locale }) {
  const zh = locale.startsWith('zh');
  const [status, setStatus] = useState<'offer'|'watching'|'ready'|'error'>('offer');
  useEffect(() => {
    if (status !== 'watching') return;
    let active = true;
    let timer: number;
    async function poll() {
      try {
        const result = await mcpBridge.callTool<{busy:boolean}>('review_workspace_status', {workspace_dir: workspace});
        if (!active) return;
        if (result.busy === false) setStatus('ready');
        else if (result.busy === true) timer = window.setTimeout(poll, 5000);
        else setStatus('error');
      } catch { if (active) setStatus('error'); }
    }
    timer = window.setTimeout(poll, 5000);
    return () => { active = false; window.clearTimeout(timer); };
  }, [status, workspace]);
  return <div class="sync-banner task-actions" role="status">
    {status === 'ready' ? <span>{zh ? '目录已空闲，可手动重试' : 'Workspace available. Retry when ready.'}</span> :
      status === 'watching' ? <>
        <span>{zh ? '等待目录空闲，需手动发送' : 'Watching for availability. Send manually.'}</span>
        <button class="btn-ghost btn-xs" onClick={() => setStatus('offer')}>{zh ? '取消提醒' : 'Stop reminder'}</button>
      </> : <>
        <span>{status === 'error' ? (zh ? '暂时无法查询目录' : 'Could not check the workspace') :
          (zh ? '目录有写入任务' : 'Another task is writing here')}</span>
        <button class="btn-ghost btn-xs" onClick={() => setStatus('watching')}>
          {zh ? '等待空闲提醒' : 'Notify when free'}
        </button>
      </>}
  </div>;
}
