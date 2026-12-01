import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { PipelineSettings, PipelineTemplate } from '@/api/settingsKunder';
import { SettingsDialog } from '@/features/settings/SettingsDialog';

export const KIND_LABELS = {
  sales: 'kunderSettings.pipelines.kinds.sales',
  sponsorship: 'kunderSettings.pipelines.kinds.sponsorship',
} as const;

const TEMPLATE_LABELS = {
  sales_b2b: 'kunderSettings.pipelines.templates.sales_b2b',
  sponsorship: 'kunderSettings.pipelines.templates.sponsorship',
  empty: 'kunderSettings.pipelines.templates.empty',
  blank: 'kunderSettings.pipelines.templates.blank',
} as const;

export interface NewPipeline {
  name: string;
  kind: PipelineSettings['kind'];
  template: PipelineTemplate;
}

interface NewPipelineDialogProps {
  busy: boolean;
  onCreate: (pipeline: NewPipeline) => void;
  onCancel: () => void;
}

/** "Ny pipeline": Namn, Typ (Försäljning / Sponsring) and "Utgå från mall". */
export function NewPipelineDialog({ busy, onCreate, onCancel }: NewPipelineDialogProps) {
  const { t } = useTranslation();
  const nameId = useId();
  const kindId = useId();
  const templateId = useId();
  const [name, setName] = useState('');
  const [kind, setKind] = useState<NewPipeline['kind']>('sales');
  const [template, setTemplate] = useState<PipelineTemplate>('sales_b2b');

  return (
    <SettingsDialog
      title={t('kunderSettings.pipelines.newTitle')}
      confirmLabel={t('kunderSettings.pipelines.create')}
      busy={busy}
      invalid={!name.trim()}
      onConfirm={() => onCreate({ name: name.trim(), kind, template })}
      onCancel={onCancel}
    >
      <div className="kunder-settings__dialog-field">
        <label htmlFor={nameId}>{t('kunderSettings.pipelines.name')}</label>
        <input
          id={nameId}
          value={name}
          maxLength={100}
          autoFocus
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      <div className="kunder-settings__dialog-field">
        <label htmlFor={kindId}>{t('kunderSettings.pipelines.kind')}</label>
        <select
          id={kindId}
          value={kind}
          onChange={(event) => {
            const next = event.target.value as NewPipeline['kind'];
            setKind(next);
            setTemplate(next === 'sponsorship' ? 'sponsorship' : 'sales_b2b');
          }}
        >
          {(Object.keys(KIND_LABELS) as NewPipeline['kind'][]).map((value) => (
            <option key={value} value={value}>
              {t(KIND_LABELS[value])}
            </option>
          ))}
        </select>
      </div>
      <div className="kunder-settings__dialog-field">
        <label htmlFor={templateId}>{t('kunderSettings.pipelines.template')}</label>
        <select
          id={templateId}
          value={template}
          onChange={(event) => setTemplate(event.target.value as PipelineTemplate)}
        >
          {(Object.keys(TEMPLATE_LABELS) as PipelineTemplate[]).map((value) => (
            <option key={value} value={value}>
              {t(TEMPLATE_LABELS[value])}
            </option>
          ))}
        </select>
      </div>
    </SettingsDialog>
  );
}
