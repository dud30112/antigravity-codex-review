import type { Locale } from './i18n';

export function fmtRelTime(iso?: string | null, locale: Locale = 'zh-CN'): string {
  if (!iso) return '';
  const diff = Math.max(0, Date.now() - Date.parse(iso));
  const sec = Math.floor(diff / 1000);
  const isZh = locale === 'zh-CN' || locale === 'zh-TW';
  if (sec < 60) return isZh ? '刚刚' : 'just now';
  const min = Math.floor(sec / 60);
  if (min < 60) return isZh ? `${min}分钟前` : `${min}m ago`;
  const hr = Math.floor(min / 60);
  if (hr < 24) return isZh ? `${hr}小时前` : `${hr}h ago`;
  const day = Math.floor(hr / 24);
  return isZh ? `${day}天前` : `${day}d ago`;
}

export function fmtTokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K`;
  return String(n);
}
