export function projectKey(path:string) {
  const normalized=path.replace(/^\\\\\?\\/,'').replace(/\\/g,'/').replace(/\/+$/,'');
  return /^([a-z]:|\/\/)/i.test(normalized)?normalized.toLowerCase():normalized;
}
export function projectPrefs():Record<string,{alias:string;seen:number}> {
  try { return JSON.parse(localStorage.getItem('review.projects')||'{}') || {}; } catch { return {}; }
}
export function rememberProject(dir:string,alias?:string){
  const key=projectKey(dir), data=projectPrefs();
  data[key]={alias:alias??data[key]?.alias??'',seen:Date.now()};
  try { localStorage.setItem('review.projects',JSON.stringify(data)); } catch {}
  return data;
}
