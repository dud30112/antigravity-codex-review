import { useRef, useState } from 'preact/hooks';
import { t, type Locale } from '../i18n';
import type { ModelCatalogEntry } from '../types';

export function effortsFor(models: ModelCatalogEntry[], slug: string) {
  const supported = models.find(m => m.slug === slug)?.efforts;
  return [...new Set(['auto', ...(supported?.length ? supported :
    ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent'])])];
}

export function effortLabel(locale: Locale, value: string) {
  if (value === 'auto') return t(locale, 'auto');
  if (!locale.startsWith('zh')) return value;
  const labels: Record<string, string> = {
    low: '低', medium: '中', high: '高', xhigh: '超高', max: '最大', ultra: '极高', persistent: '持续',
  };
  return labels[value] || value;
}

interface Props {
  locale: Locale;
  label: string;
  depthLabel: string;
  models: ModelCatalogEntry[];
  model: string;
  effort: string;
  onModel: (slug: string) => void;
  onEffort: (effort: string) => void;
}

export function ModelPicker({ locale, label, depthLabel, models, model, effort, onModel, onEffort }: Props) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const trigger = useRef<HTMLButtonElement>(null);
  const current = models.find(m => m.slug === model);
  const id = query.trim();
  const choices = current || !model ? models : [{ slug: model, display_name: model }, ...models];
  const matches = choices.filter(m =>
    [m.slug, m.display_name].some(s => s?.toLowerCase().includes(id.toLowerCase())));
  const custom = id && !/\s/.test(id) && !choices.some(m => m.slug.toLowerCase() === id.toLowerCase());
  const choose = (slug: string) => {
    onModel(slug);
    if (!effortsFor(models, slug).includes(effort)) onEffort('auto');
    setOpen(false);
    trigger.current?.focus();
  };

  return <div class="model-row">
    <div class="field model-picker" onBlur={e => {
      if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(false);
    }} onKeyDown={e => {
      if (open && e.key === 'Escape') {
        e.stopPropagation();
        setOpen(false);
        trigger.current?.focus();
      }
    }}>
      <span>{label}</span>
      <button ref={trigger} type="button" class="model-trigger" aria-expanded={open}
        aria-label={label} title={model} onClick={() => { setQuery(''); setOpen(!open); }}>
        <span class="truncate">{current?.display_name || model}</span><span>▾</span>
      </button>
      {open && <div class="model-menu">
        <input ref={el => { if (el && !el.value) el.focus(); }}
          aria-label={t(locale, 'searchModels')} placeholder={t(locale, 'searchModels')}
          value={query} spellcheck={false} onInput={e => setQuery(e.currentTarget.value)}
          onKeyDown={e => {
            if (e.isComposing) return;
            if (e.key === 'Enter' && id) {
              const exact = matches.find(m => m.slug.toLowerCase() === id.toLowerCase());
              if (exact || matches.length === 1) choose((exact || matches[0]).slug);
              else if (!matches.length && custom) choose(id);
            }
          }} />
        <div class="model-list">
          {matches.map(m => <button type="button" key={m.slug} title={m.slug}
            aria-pressed={model === m.slug} onClick={() => choose(m.slug)}>
            {m.display_name || m.slug}<span>{model === m.slug && '✓'}</span>
          </button>)}
          {custom && <button type="button" onClick={() => choose(id)}>{t(locale, 'customId')} · {id}</button>}
        </div>
      </div>}
    </div>
    <label class="field">
      <span>{depthLabel}</span>
      <select value={effort} onChange={e => onEffort(e.currentTarget.value)}>
        {effortsFor(models, model).map(v =>
          <option key={v} value={v}>{effortLabel(locale, v)}</option>)}
      </select>
    </label>
  </div>;
}
