import { useEffect, useMemo, useState } from 'preact/hooks';
import type { WorktreeDiffPayload } from '../types';
import { parseUnifiedDiff } from '../markdown';
import { t, type Locale } from '../i18n';
import { ConfirmModal } from './ConfirmModal';
import { IconChevron, IconClose, IconFile, IconTrash } from './Icons';

interface Props {
  locale: Locale;
  diff: WorktreeDiffPayload | null;
  loading: boolean;
  onClose: () => void;
  onOpenFile: (path: string) => void;
  onRemoveWorktree?: () => Promise<void> | void;
}

export function DiffModal({ locale, diff, loading, onClose, onOpenFile, onRemoveWorktree }: Props) {
  const files = useMemo(() => parseUnifiedDiff(diff?.diff ?? ''), [diff?.diff]);
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({});
  const [confirmRemove, setConfirmRemove] = useState(false);
  const [removing, setRemoving] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !confirmRemove) onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [confirmRemove, onClose]);

  const toggle = (path: string) => setCollapsed((prev) => ({ ...prev, [path]: !prev[path] }));
  const setAll = (val: boolean) => {
    const next: Record<string, boolean> = {};
    for (const f of files) next[f.path] = val;
    setCollapsed(next);
  };

  const totals = useMemo(() => {
    let add = 0;
    let del = 0;
    for (const f of files) {
      add += f.additions;
      del += f.deletions;
    }
    return { add, del };
  }, [files]);

  const statusText =
    diff?.status_lines && diff.status_lines.length > 0
      ? diff.status_lines.join('\n')
      : diff?.status_short || '';

  return (
    <div class="modal-backdrop" onClick={onClose}>
      <div
        class="modal-panel modal-diff"
        role="dialog"
        aria-modal="true"
        aria-labelledby="diff-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div class="modal-head">
          <div class="min-w-0">
            <div class="diff-title-row">
              <h3 id="diff-modal-title">{t(locale, 'diffTitle')}</h3>
              {files.length > 0 && (
                <span class="diff-summary tabular">
                  {files.length} files · <span class="diff-add-stat">+{totals.add}</span>{' '}
                  <span class="diff-del-stat">-{totals.del}</span>
                </span>
              )}
              {typeof diff?.unmerged_commits === 'number' && diff.unmerged_commits > 0 && (
                <span class="badge badge-warning">
                  {t(locale, 'unmergedCommits', { n: diff.unmerged_commits })}
                </span>
              )}
            </div>
            {(diff?.shared || diff?.branch) && (
              <div class="muted mono small truncate">{diff.shared ? "共享工作区 · 可能包含其他任务的更改" : diff.branch} · {diff.worktree_path}</div>
            )}
          </div>
          <div class="modal-head-actions">
            {files.length > 0 && (
              <>
                <button type="button" class="btn-ghost btn-xs" onClick={() => setAll(false)}>
                  {t(locale, 'expandAll')}
                </button>
                <button type="button" class="btn-ghost btn-xs" onClick={() => setAll(true)}>
                  {t(locale, 'collapseAll')}
                </button>
              </>
            )}
            {onRemoveWorktree && diff?.available && !diff.shared && (
              <button
                type="button"
                class="btn-danger-ghost btn-xs"
                onClick={() => setConfirmRemove(true)}
              >
                <IconTrash /> {t(locale, 'removeWorktree')}
              </button>
            )}
            <button type="button" class="btn-icon" aria-label={t(locale, 'close')} onClick={onClose}>
              <IconClose />
            </button>
          </div>
        </div>

        <div class="modal-body">
          {loading ? (
            <div class="ov-empty"><div class="spinner" /></div>
          ) : !diff?.available ? (
            <div class="ov-empty muted">{diff?.error || t(locale, 'noDiff')}</div>
          ) : (
            <>
              {diff.truncated && (
                <div class="warn-banner">{t(locale, 'diffTruncated')}</div>
              )}
              {statusText && <pre class="diff-status-box">{statusText}</pre>}
              {files.map((f) => {
                const isClosed = Boolean(collapsed[f.path]);
                const absPath = diff.worktree_path
                  ? `${diff.worktree_path.replace(/[\\/]+$/, '')}/${f.path}`
                  : f.path;
                return (
                  <div key={f.path} class="diff-file">
                    <div class="diff-file-head">
                      <button type="button" class="diff-toggle" onClick={() => toggle(f.path)}>
                        <IconChevron class={isClosed ? '' : 'rot-90'} />
                        <span class="mono">{f.path}</span>
                        {f.isUntracked && <span class="badge badge-ok">NEW</span>}
                      </button>
                      <div class="diff-file-meta tabular">
                        <span class="diff-add-stat">+{f.additions}</span>
                        <span class="diff-del-stat">-{f.deletions}</span>
                        <button
                          type="button"
                          class="btn-ghost btn-xs"
                          onClick={() => onOpenFile(absPath)}
                          title={t(locale, 'openInAgy')}
                        >
                          <IconFile /> {t(locale, 'openInAgy')}
                        </button>
                      </div>
                    </div>
                    {!isClosed && (
                      <div class="diff-code" role="region" aria-label={f.path}>
                        {f.lines.map((ln, idx) => (
                          <div key={idx} class={`diff-ln diff-${ln.type}`}>
                            <span class="diff-num tabular">{ln.oldNum ?? ''}</span>
                            <span class="diff-num tabular">{ln.newNum ?? ''}</span>
                            <span class="diff-txt">{ln.text}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}
            </>
          )}
        </div>
      </div>

      {confirmRemove && (
        <ConfirmModal
          locale={locale}
          title={t(locale, 'removeWorktree')}
          message={t(locale, 'confirmRemoveWorktree')}
          busy={removing}
          onCancel={() => setConfirmRemove(false)}
          onConfirm={async () => {
            setRemoving(true);
            try {
              await onRemoveWorktree?.();
              setConfirmRemove(false);
            } finally {
              setRemoving(false);
            }
          }}
        />
      )}
    </div>
  );
}
