import {useState} from 'preact/hooks';
import {ConfirmModal} from './ConfirmModal';
import {t, type Locale} from '../i18n';

interface Props {
  locale: Locale;
  worktree: boolean;
  onCancel: () => void;
  onConfirm: (worktree:boolean, outputs:boolean) => Promise<void>;
}
export function DeleteSessionDialog({locale,worktree,onCancel,onConfirm}:Props) {
  const [removeTree, setTree] = useState(false);
  const [outputs, setOutputs] = useState(false);
  const [busy,setBusy] = useState(false);
  const zh = locale.startsWith('zh');
  return <ConfirmModal locale={locale} title={t(locale,'delete')} message={t(locale,'confirmDelete')}
    busy={busy} onCancel={onCancel} onConfirm={async()=>{
      setBusy(true);
      try { await onConfirm(removeTree,outputs); } finally { setBusy(false); }
    }}>
    {worktree && <label class="field-row"><input type="checkbox" checked={removeTree} disabled={busy}
      onChange={e=>setTree(e.currentTarget.checked)}/>
      {zh?'同时移除已合并且无改动的 Worktree':'Also remove clean, merged worktree'}</label>}
    <label class="field-row"><input type="checkbox" checked={outputs} disabled={busy}
      onChange={e=>setOutputs(e.currentTarget.checked)}/>
      {zh?'同时删除任务输出和日志':'Also delete task outputs and logs'}</label>
  </ConfirmModal>;
}
