import { type FormEvent, useEffect, useId, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import '@/components/records/records.css';

interface SaveMappingDialogProps {
  busy: boolean;
  error: string | null;
  onSave: (name: string) => void;
  onCancel: () => void;
}

/** "Spara mappning…": the name of the template, e.g. "Mässlista" (#66). */
export function SaveMappingDialog({ busy, error, onSave, onCancel }: SaveMappingDialogProps) {
  const { t } = useTranslation();
  const titleId = useId();
  const inputId = useId();
  const errorId = useId();
  const input = useRef<HTMLInputElement>(null);
  const [name, setName] = useState('');

  useEffect(() => {
    input.current?.focus();
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onCancel();
    }
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [onCancel]);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (name.trim()) onSave(name.trim());
  }

  return (
    <div className="dialog-backdrop">
      <form
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={submit}
        noValidate
      >
        <h2 id={titleId}>{t('imports.map.templates.dialogTitle')}</h2>
        <label htmlFor={inputId}>{t('imports.map.templates.nameLabel')}</label>
        <input
          ref={input}
          id={inputId}
          type="text"
          maxLength={100}
          value={name}
          placeholder={t('imports.map.templates.namePlaceholder')}
          aria-invalid={error ? true : undefined}
          aria-describedby={error ? errorId : undefined}
          onChange={(event) => setName(event.target.value)}
        />
        {error && (
          <p id={errorId} role="alert">
            {error}
          </p>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('imports.map.templates.cancel')}
          </button>
          <button type="submit" className="button button--primary" disabled={busy || !name.trim()}>
            {t('imports.map.templates.saveConfirm')}
          </button>
        </div>
      </form>
    </div>
  );
}
