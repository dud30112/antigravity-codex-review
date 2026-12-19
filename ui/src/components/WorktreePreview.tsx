import {useEffect, useState} from 'preact/hooks';
import {mcpBridge} from '../mcp';
import {t, type Locale} from '../i18n';

interface Row {path:string; status:string; changes:number}
interface Props {locale:Locale; close:()=>void; execute:(paths:string[])=>Promise<void>}

export function WorktreePreview({locale,close,execute}:Props) {
  const zh = locale.startsWith('zh');
  const [rows,setRows]=useState<Row[]>();
  const [paths,setPaths]=useState<string[]>([]);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const labels:Record<string,string>=zh
    ? {running:'运行中',unknown:'无法核实，已保留',dirty:'有未提交或未跟踪的文件',unmerged:'有未合并提交',clean:'可清理'}
    : {running:'Running',unknown:'Unverified, retained',dirty:'Working files present',unmerged:'Unmerged commits',clean:'Clean'};
  useEffect(()=>{
    let active=true;
    mcpBridge.callTool<{items:Row[],errors:string[]}>('review_prune_worktrees',{}).then(res=>{
      if(!active) return;
      setRows(res.items||[]);
      setError((res.errors||[]).join(' · '));
    }).catch(e=>{if(active)setError(String(e))});
    return ()=>{active=false};
  },[]);
  useEffect(()=>{
    const key=(e:KeyboardEvent)=>{if(e.key==='Escape'&&!busy)close()};
    window.addEventListener('keydown',key);
    return ()=>window.removeEventListener('keydown',key);
  },[busy,close]);
  return <div class="modal-backdrop" onClick={e=>{e.stopPropagation();if(!busy)close()}}>
    <div class="modal-panel" role="dialog" aria-modal="true" onClick={e=>e.stopPropagation()}>
      <div class="modal-head"><h3>{t(locale,'pruneWorktrees')}</h3></div>
      <div class="modal-body form-grid">
        <span>{t(locale,'confirmPruneWorktrees')}</span>
        {error && <div class="error-banner">{error}</div>}
        {!rows && !error && <div class="spinner"/>}
        {rows?.length===0 && !error && <span>{zh?'没有托管的工作树':'No managed worktrees'}</span>}
        {rows?.map(row=><label class="field-row" key={row.path}>
          <input type="checkbox" checked={paths.includes(row.path)} disabled={busy||row.status!=='clean'}
            onChange={e=>setPaths(e.currentTarget.checked?[...paths,row.path]:paths.filter(x=>x!==row.path))}/>
          <span style={{overflowWrap:'anywhere'}}>{row.path}<br/><small>{labels[row.status]} {row.changes||''}</small></span>
        </label>)}
      </div>
      <div class="modal-foot">
        <button class="btn-ghost" disabled={busy} onClick={close}>{t(locale,'cancel')}</button>
        <button class="btn-danger" disabled={!paths.length||busy} onClick={async()=>{
          setBusy(true);
          try { await execute(paths); close(); }
          catch(e){setError(String(e))}
          finally{setBusy(false)}
        }}>{t(locale,'confirm')} ({paths.length})</button>
      </div>
    </div>
  </div>;
}
