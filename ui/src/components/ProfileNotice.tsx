import { t, type Locale } from '../i18n';
import { profileComparison } from '../sessionView';
import type { TurnDetail } from '../types';

export function ProfileNotice({ turn, locale, current = false }: {
  turn: TurnDetail; locale: Locale; current?: boolean;
}) {
  const zh = locale.startsWith('zh');
  const comparison = profileComparison(turn, locale);
  const reason = comparison?.reason || (zh ? '设置不一致' : 'Settings differ');
  return (
    <details class="profile-notice" open={current}>
      <summary>
        {current && <>{t(locale, 'round', { n: turn.round_index })} · </>}
        <strong>{reason}</strong> · {zh ? '未入队' : 'Not queued'}
      </summary>
      {comparison ? (
        <table>
          <thead>
            <tr>
              <th scope="col">{zh ? '派单时的设置' : 'At dispatch'}</th>
              <th scope="col">{zh ? '模型' : 'Model'}</th>
              <th scope="col">{zh ? '推理强度' : 'Reasoning effort'}</th>
            </tr>
          </thead>
          <tbody>
            {[
              [zh ? 'Codex Review 请求' : 'Review request', turn.model, turn.effort],
              [zh ? 'Codex 桌面原会话' : 'Codex Desktop', comparison.desktopModel, comparison.desktopEffort],
            ].map(([label, model, effort]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td class={comparison.modelDiff ? 'different' : ''}>{model}</td>
                <td class={comparison.effortDiff ? 'different' : ''}>{effort}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p>{turn.error_reason}</p>}
      {current && <p>{zh
        ? '桌面队列沿用原会话设置。请统一两边的设置，或确认本轮使用桌面设置后再派单。'
        : 'The queue uses the original Desktop settings. Match the settings or approve the Desktop settings for this turn before resending.'}</p>}
    </details>
  );
}
