import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router';

import {
  type BatchDetail,
  type BatchSource,
  createBatch,
  deleteBatch,
  outreachKey,
  startBatch,
  useBatch,
} from '@/api/outreachBatches';
import { PageHeader } from '@/components/shell/PageHeader';
import { ConfirmStep } from '@/features/batch-outreach/ConfirmStep';
import { PreviewStep } from '@/features/batch-outreach/PreviewStep';
import { RecipientStep } from '@/features/batch-outreach/RecipientStep';
import { type TextChoice, TemplateStep } from '@/features/batch-outreach/TemplateStep';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { orgPath, useOrg } from '@/org/useOrg';

import '@/features/batch-outreach/batch-outreach.css';

const STEPS = ['recipients', 'template', 'preview', 'confirm'] as const;
type Step = (typeof STEPS)[number];
const STEP_LABELS = {
  recipients: 'batchOutreach.steps.recipients',
  template: 'batchOutreach.steps.template',
  preview: 'batchOutreach.steps.preview',
  confirm: 'batchOutreach.steps.confirm',
} as const satisfies Record<Step, string>;

function today(): string {
  return new Date().toLocaleDateString('sv-SE');
}

function message(caught: unknown, fallback: string): string {
  return caught instanceof ApiError ? errorMessage(caught) : fallback;
}

/**
 * `/o/:orgSlug/utskick/ny` (#145): Mottagare, Mall, Förhandsgranska, Bekräfta. The
 * recipients come with the navigation (a selection or a saved view); `?batch=<id>` goes on
 * with a batch still in preview. The last button makes the drafts; nothing is sent.
 */
export function BatchOutreachWizardPage() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const slug = organization.slug;
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const location = useLocation();
  const [search] = useSearchParams();
  const source = (location.state as { source?: BatchSource } | null)?.source ?? null;
  const resumeId = search.get('batch') ?? undefined;
  const resumed = useBatch(resumeId);
  const [step, setStep] = useState<Step>(resumeId ? 'preview' : 'recipients');
  const [made, setBatch] = useState<BatchDetail | null>(null);
  // A resumed batch until the member changes it here.
  const batch = made ?? resumed.data ?? null;
  const [text, setText] = useState<TextChoice>({
    mode: 'template',
    templateId: '',
    subject: '',
    body: '',
    name: t('batchOutreach.defaultName', { date: today() }),
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const title = t('batchOutreach.wizard.title');
  const crumbs = [
    { label: t('batchOutreach.list.title'), to: orgPath(slug, '/utskick') },
    { label: title },
  ];

  if (!source && !resumeId) {
    return (
      <>
        <PageHeader title={title} breadcrumbs={crumbs} />
        <section className="state">
          <p>{t('batchOutreach.wizard.noSource')}</p>
          <p>
            <Link to={orgPath(slug, '/people')}>{t('nav.people')}</Link>
            {' · '}
            <Link to={orgPath(slug, '/companies')}>{t('nav.companies')}</Link>
          </p>
        </section>
      </>
    );
  }
  if (resumeId && resumed.isError) {
    return (
      <>
        <PageHeader title={title} breadcrumbs={crumbs} />
        <section className="state">
          <p role="alert">{t('batchOutreach.notFound')}</p>
        </section>
      </>
    );
  }

  async function makePreview() {
    if (!source) return;
    setBusy(true);
    setError(null);
    try {
      if (batch) {
        // A new text: the old preview goes, the new one is rendered from the same recipients.
        await deleteBatch(slug, batch.id).catch(() => undefined);
      }
      const made = await createBatch(
        slug,
        source,
        text.mode === 'template'
          ? { template_id: text.templateId, name: text.name }
          : { subject: text.subject, body: text.body, name: text.name },
      );
      setBatch(made);
      setStep('preview');
    } catch (caught) {
      setError(message(caught, t('errors.generic')));
    } finally {
      setBusy(false);
    }
  }

  async function create() {
    if (!batch) return;
    setBusy(true);
    setError(null);
    try {
      await startBatch(slug, batch.id);
      await queryClient.invalidateQueries({ queryKey: outreachKey(slug) });
      navigate(orgPath(slug, `/utskick/${batch.id}`));
    } catch (caught) {
      setError(message(caught, t('errors.generic')));
      setBusy(false);
    }
  }

  const current = STEPS.indexOf(step);
  return (
    <>
      <PageHeader title={title} breadcrumbs={crumbs} />
      <div className="batch-outreach">
        <ol className="batch-outreach__steps">
          {STEPS.map((name, index) => (
            <li
              key={name}
              aria-current={index === current ? 'step' : undefined}
              className={index < current ? 'is-done' : undefined}
            >
              {t(STEP_LABELS[name])}
            </li>
          ))}
        </ol>
        <h2>{t(STEP_LABELS[step])}</h2>
        {step === 'recipients' && source && (
          <RecipientStep
            source={source}
            onNext={() => setStep('template')}
            onCancel={() => navigate(-1)}
          />
        )}
        {step === 'template' && (
          <TemplateStep
            value={text}
            onChange={setText}
            busy={busy}
            error={error}
            onBack={() => setStep('recipients')}
            onNext={() => void makePreview()}
          />
        )}
        {step === 'preview' && batch && (
          <PreviewStep
            batch={batch}
            onBatch={setBatch}
            onBack={source ? () => setStep('template') : null}
            onNext={() => {
              setError(null);
              setStep('confirm');
            }}
          />
        )}
        {step === 'preview' && !batch && <p>{t('batchOutreach.recipients.loading')}</p>}
        {step === 'confirm' && batch && (
          <ConfirmStep
            batch={batch}
            busy={busy}
            error={error}
            onBack={() => setStep('preview')}
            onCreate={() => void create()}
          />
        )}
      </div>
    </>
  );
}
