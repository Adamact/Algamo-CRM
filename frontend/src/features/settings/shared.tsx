import { type DragEvent, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { ACCENT_NAMES, accentHex } from '@/org/accent';

import './kunder-settings.css';

/** `list` with the item at `from` moved to `to`. */
export function moveItem<T>(list: readonly T[], from: number, to: number): T[] {
  const next = [...list];
  const [item] = next.splice(from, 1);
  if (item !== undefined) next.splice(Math.max(0, Math.min(to, next.length)), 0, item);
  return next;
}

/**
 * Run a settings write: busy flag, a toast with the API's message on failure, then
 * `refresh` either way so the page shows what the server has.
 */
export function useSettingsAction(refresh: () => Promise<unknown>) {
  const { t } = useTranslation();
  const toast = useToast();
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<unknown>, success?: string): Promise<boolean> {
    setBusy(true);
    try {
      await action();
      if (success) toast({ message: success });
      return true;
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
      return false;
    } finally {
      await refresh();
      setBusy(false);
    }
  }

  return { busy, run };
}

/**
 * Native drag-and-drop for a row list, next to the "Flytta upp/ned" buttons (keyboard).
 * `onDrop(from, to)` gets list indexes.
 */
export function useRowDrag(onDrop: (from: number, to: number) => void) {
  const [dragging, setDragging] = useState<number | null>(null);
  return (index: number) => ({
    draggable: true,
    onDragStart: (event: DragEvent) => {
      event.dataTransfer.effectAllowed = 'move';
      setDragging(index);
    },
    onDragOver: (event: DragEvent) => {
      if (dragging !== null) event.preventDefault();
    },
    onDrop: (event: DragEvent) => {
      event.preventDefault();
      if (dragging !== null && dragging !== index) onDrop(dragging, index);
      setDragging(null);
    },
    onDragEnd: () => setDragging(null),
    'data-dragging': dragging === index ? 'true' : undefined,
  });
}

interface ColorSelectProps {
  label: string;
  value: string | null;
  disabled?: boolean;
  onChange: (color: string | null) => void;
}

/** One of the eight preset colors, or none. */
export function ColorSelect({ label, value, disabled, onChange }: ColorSelectProps) {
  const { t } = useTranslation();
  return (
    <span className="kunder-settings__color">
      <span
        className="kunder-settings__swatch"
        aria-hidden="true"
        style={{ background: value ? accentHex(value) : 'transparent' }}
      />
      <select
        aria-label={label}
        value={value ?? ''}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value || null)}
      >
        <option value="">{t('kunderSettings.noColor')}</option>
        {ACCENT_NAMES.map((name) => (
          <option key={name} value={name}>
            {t(`settings.colors.${name}`)}
          </option>
        ))}
      </select>
    </span>
  );
}

interface MoveButtonsProps {
  index: number;
  count: number;
  name: string;
  disabled?: boolean;
  onMove: (from: number, to: number) => void;
}

/** "Flytta upp" / "Flytta ned": the keyboard way to reorder. */
export function MoveButtons({ index, count, name, disabled, onMove }: MoveButtonsProps) {
  const { t } = useTranslation();
  return (
    <span className="kunder-settings__move">
      <button
        type="button"
        className="button button--small"
        aria-label={t('kunderSettings.moveUp', { name })}
        disabled={disabled || index === 0}
        onClick={() => onMove(index, index - 1)}
      >
        ↑
      </button>
      <button
        type="button"
        className="button button--small"
        aria-label={t('kunderSettings.moveDown', { name })}
        disabled={disabled || index === count - 1}
        onClick={() => onMove(index, index + 1)}
      >
        ↓
      </button>
    </span>
  );
}
