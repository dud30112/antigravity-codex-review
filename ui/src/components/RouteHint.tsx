import {useEffect,useState} from 'preact/hooks';
import {mcpBridge} from '../mcp';
import {t,type Locale} from '../i18n';
import type {ReviewSettings} from '../types';

interface Route {
  model:string; effort:string; reason:string; guarded:boolean; confirm:boolean;
  upgrade:string; upgrade_effort:string;
}
interface Props {
  locale:Locale; settings: ReviewSettings|null; mode:string;
  model:string; effort:string; inheritedEffort?:boolean; previous?:boolean; fallback?:boolean; tier?:string;
  choose?:(model:string,effort:string)=>void;
}
export function RouteHint({locale,settings,mode,model,effort,inheritedEffort=false,previous=false,fallback,tier='standard',choose}:Props) {
  const [route,setRoute]=useState<Route|null>(null);
  useEffect(()=>{
    let active=true, seq=0;
    setRoute(null);
    const refresh=async()=>{
      const token=++seq;
      try {
        const res=await mcpBridge.callTool<Route>('review_preview_route',{
          mode,model,reasoning_effort:effort==='auto'?'':effort,previous_model:previous,inherited_effort:inheritedEffort,task_tier:tier,
        });
        if (active && token===seq) setRoute(res.model?res:null);
      } catch { if(active && token===seq) setRoute(null); }
    };
    void refresh();
    window.addEventListener('review-quota',refresh);
    return ()=>{active=false;window.removeEventListener('review-quota',refresh)};
  },[mode,model,effort,previous,settings,tier,inheritedEffort]);
  if(!route) return null;
  const why=route.guarded?t(locale,'quotaLimit'):fallback?t(locale,'fallbackRoute'):
    previous?t(locale,'lastModel'):model?t(locale,'manualModel'):
    settings?.routing_mode==='silent_best'?t(locale,'escalationModel'):t(locale,'defaultModel');
  return <div class="route-hint" title={route.reason}>
    <span class="truncate">{t(locale,'expected')} {route.model} · {route.effort} · {why}</span>
    {route.confirm && choose && <button type="button" class="btn-ghost btn-xs"
      onClick={()=>choose(route.upgrade,route.upgrade_effort)}>{t(locale,'confirm')} ↑ {route.upgrade}</button>}
  </div>;
}
