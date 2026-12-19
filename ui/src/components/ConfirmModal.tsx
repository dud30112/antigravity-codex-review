import { useEffect } from 'preact/hooks';
import { t, type Locale } from '../i18n';
import { IconClose } from './Icons';

interface ConfirmModalProps {
  locale: Locale;
  title: string;
  message: string;
  children?: import("preact").ComponentChildren;
  danger?: boolean;
  busy?: boolean;
  onConfirm: () => void | Promise<void>;
  onCancel: () => void;
}

export function ConfirmModal({
  locale,
  title,
  message, children,
  danger = true,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmModalProps) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onCancel();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onCancel]);

  return (
    <div class="modal-backdrop" onClick={() => !busy && onCancel()}>
      <div
        class="modal-panel modal-sm"
        role="dialog"
        aria-modal="true"
        aria-labelledby="confirm-modal-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div class="modal-head">
          <h3 id="confirm-modal-title">{title}</h3>
          <button
            type="button"
            class="btn-icon"
            aria-label={t(locale, 'close')}
            disabled={busy}
            onClick={onCancel}
          >
            <IconClose />
          </button>
        </div>
        <div class="modal-body">
          <p class="confirm-msg">{message}</p>
          {children}
        </div>
        <div class="modal-foot">
          <button type="button" class="btn-ghost" disabled={busy} onClick={onCancel}>
            {t(locale, 'cancel')}
          </button>
          <button
            type="button"
            class={danger ? 'btn-danger' : 'btn-primary'}
            disabled={busy}
            onClick={() => void onConfirm()}
          >
            {t(locale, 'confirm')}
          </button>
        </div>
      </div>
    </div>
  );
}
