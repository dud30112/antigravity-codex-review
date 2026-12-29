import { useMemo, useState } from 'preact/hooks';
import { t, type Locale } from '../i18n';
import { extractReviewFindings, renderMarkdown } from '../markdown';
import { mcpBridge } from '../mcp';
import type {TurnDetail} from '../types';
import { ProfileNotice } from './ProfileNotice';
import {IconChevron,IconCopy,IconFile,IconPlus,IconSpark,IconTerminal} from './Icons';

function MarkdownBlock({ text }: { text: string }) {
  const html = useMemo(() => renderMarkdown(text), [text]);
  return <div class="md-body" dangerouslySetInnerHTML={{ __html: html }} />;
}

interface TurnViewProps {
  onExpand:()=>Promise<TurnDetail>;
  turn: TurnDetail;
  profileShownAbove?: boolean;
  locale: Locale;
  baseDir: string;
  onOpenFile: (path: string) => void;
  onSendToAgy: (text: string) => void;
  onAttachContext: (text: string) => void;
  onCopy: (text: string) => void;
}

export function TurnView({
  turn,onExpand,profileShownAbove,
  locale,
  baseDir,
  onOpenFile,
  onSendToAgy,
  onAttachContext,
  onCopy,
}: TurnViewProps) {
  const [showReasoning, setShowReasoning] = useState(false);
  const [fetching,setFetching]=useState(false);
  const [fetchError,setFetchError]=useState('');
  const [showCommands, setShowCommands] = useState(false);
  const [showCommentary, setShowCommentary] = useState(false);
  const mismatch = turn.status === 'awaiting_confirmation';

  // Separate progress commentary from final review answer (fixes M12)
  const nonEmpty = turn.assistant_messages.filter((m) => m.text.trim());
  const commentaryBlocks = nonEmpty.filter((m) => m.phase === 'commentary');
  const finalBlocks = nonEmpty.filter((m) => m.phase !== 'commentary');
  const displayBlocks = finalBlocks.length > 0 ? finalBlocks : nonEmpty;
  const combinedFinal = displayBlocks.map((b) => b.text).join('\n\n');
  const findings = useMemo(() => extractReviewFindings(combinedFinal), [combinedFinal]);

  const resolveFile = (p: string) => {
    if (/^[a-zA-Z]:[\\/]/.test(p) || p.startsWith('/')) return p;
    return baseDir ? `${baseDir.replace(/[\\/]+$/, '')}/${p}` : p;
  };

  return (
    <article id={"round-"+turn.round_index} class="turn-section">
      <div class="turn-meta">
        <button class="btn-ghost btn-xs" disabled={fetching} onClick={async()=>{
          setFetching(true);
          try{
            const data=turn.deferred?await onExpand():turn;
            onCopy([data.prompt,...data.assistant_messages.filter(m=>m.phase!=='commentary').map(m=>m.text),data.error_reason].filter(Boolean).join('\n\n'));
          }catch(e){setFetchError(String(e))}finally{setFetching(false)}
        }}>{t(locale,'copyTurn')}</button>
        <span class="turn-badge">{t(locale, 'round', { n: turn.round_index })}</span>
        <span class={`dot dot-${turn.status}`} />
        {turn.compacted && <span class="muted small">{locale.startsWith('zh') ? '上下文已压缩' : 'Context compacted'}</span>}
        {mismatch && <span class="confirmation-label small">{locale.startsWith('zh') ? '等待确认 · 未入队' : 'Awaiting confirmation · Not queued'}</span>}
        {!mismatch && turn.model && <span class="muted mono small">{turn.model}</span>}
        {!mismatch && turn.effort && <span class="muted small">· {turn.effort}</span>}
        {!mismatch && turn.duration_ms ? (
          <span class="muted small tabular">· {(turn.duration_ms / 1000).toFixed(1)}s</span>
        ) : null}
        {findings.total > 0 && (
          <div class="findings-strip">
            {findings.p0 > 0 && <span class="sev-badge sev-p0">P0 {findings.p0}</span>}
            {findings.p1 > 0 && <span class="sev-badge sev-p1">P1 {findings.p1}</span>}
            {findings.p2 > 0 && <span class="sev-badge sev-p2">P2 {findings.p2}</span>}
          </div>
        )}
      </div>

      {turn.prompt && (
        <div class="user-bubble">
          <div class="user-bubble-text">{turn.prompt}</div>
        </div>
      )}

      {turn.deferred && <button class="fold-chip" disabled={fetching} onClick={async()=>{
        setFetching(true);
        try { await onExpand(); setFetchError(''); } catch(e){setFetchError(String(e))} finally {setFetching(false)}
      }}>{fetching?'…':t(locale,'expandTurn')}{turn.command_count>0 && ' · '+turn.command_count+' '+t(locale,'cmdUnit')}</button>}
      {fetchError && <small>{fetchError}</small>}
      {(turn.reasoning_summaries.length > 0 ||
        turn.commands.length > 0 ||
        (commentaryBlocks.length > 0 && finalBlocks.length > 0)) && (
        <div class="fold-bar">
          {turn.reasoning_summaries.length > 0 && (
            <button type="button" class="fold-chip" onClick={() => setShowReasoning((v) => !v)}>
              <IconChevron class={showReasoning ? 'rot-90' : ''} />
              <span>{t(locale, 'reasoning')} ({turn.reasoning_summaries.length})</span>
            </button>
          )}
          {commentaryBlocks.length > 0 && finalBlocks.length > 0 && (
            <button type="button" class="fold-chip" onClick={() => setShowCommentary((v) => !v)}>
              <IconChevron class={showCommentary ? 'rot-90' : ''} />
              <span>{t(locale, 'progressLog')} ({commentaryBlocks.length})</span>
            </button>
          )}
          {turn.commands.length > 0 && (
            <button type="button" class="fold-chip" onClick={() => setShowCommands((v) => !v)}>
              <IconTerminal />
              <span>{t(locale, 'commands')} ({turn.commands.length})</span>
            </button>
          )}
        </div>
      )}

      {showReasoning && turn.reasoning_summaries.length > 0 && (
        <div class="fold-body">
          {turn.reasoning_summaries.map((r, i) => (
            <p key={i} class="reasoning-line">{r}</p>
          ))}
        </div>
      )}

      {showCommentary && commentaryBlocks.length > 0 && (
        <div class="fold-body">
          {commentaryBlocks.map((blk) => (
            <MarkdownBlock key={blk.id} text={blk.text} />
          ))}
        </div>
      )}

      {showCommands && turn.commands.length > 0 && (
        <div class="fold-body">
          {turn.commands.map((c) => (
            <div key={c.id} class="cmd-item">
              <div class="cmd-top">
                <code class="cmd-str">{c.command}</code>
                <span class={`badge badge-${c.exit_code === 0 ? 'ok' : c.exit_code == null ? 'warning' : 'error'}`}>
                  {c.exit_code ?? c.status}
                </span>
              </div>
              {c.output_preview && <pre class="cmd-out">{c.output_preview}</pre>}
            </div>
          ))}
        </div>
      )}

      {turn.desktop_warning && <div class="error-banner" role="alert">{turn.desktop_warning}</div>}
      {mismatch
        ? !profileShownAbove && <ProfileNotice turn={turn} locale={locale} />
        : turn.error_reason && <div class="error-banner">{turn.error_reason}</div>}

      <div class="assistant-prose">
        {displayBlocks.map((blk) => (
          <MarkdownBlock key={blk.id} text={blk.text} />
        ))}
      </div>

      {turn.changed_files.length > 0 && (
        <div class="changed-files">
          <span class="muted small">{t(locale, 'changedFiles')}:</span>
          {turn.changed_files.map((f) => (
            <button
              key={f.path}
              type="button"
              class="file-chip"
              onClick={() => onOpenFile(resolveFile(f.path))}
              title={t(locale, 'openInAgy')}
            >
              <IconFile />
              <span class="mono">{f.path}</span>
              <span class={`chg-${f.change_type}`}>{f.change_type[0]?.toUpperCase()}</span>
            </button>
          ))}
        </div>
      )}

      {([['workspace_changes',locale.startsWith('zh')?'同期其他变化':'Other changes during this run'],
        ['preexisting_changes',locale.startsWith('zh')?'任务前已有修改':'Existing changes']] as const).map(([key,label])=>{
          const files=turn[key];
          if(!files?.length)return null;
          return <details key={key} class="change-origin">
            <summary>{label} · {files.length}</summary>
            {files.map(file=><button class="file-chip" key={file} onClick={()=>onOpenFile(resolveFile(file))}>{file}</button>)}
          </details>;
        })}
      {combinedFinal && !turn.preview_only && (
        <div class="turn-actions">
          <button type="button" class="btn-ghost btn-xs" onClick={() => onCopy(combinedFinal)}>
            <IconCopy /> {t(locale, 'copy')}
          </button>
          {mcpBridge.caps.canUpdateContext && (
            <button type="button" class="btn-ghost btn-xs" onClick={() => onAttachContext(combinedFinal)}>
              <IconPlus /> {t(locale, 'attachContext')}
            </button>
          )}
          {mcpBridge.caps.canMessage && (
            <button type="button" class="btn-accent btn-xs" onClick={() => onSendToAgy(combinedFinal)}>
              <IconSpark /> {t(locale, 'sendToAgy')}
            </button>
          )}
        </div>
      )}
    </article>
  );
}
