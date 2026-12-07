import { useTranslation } from 'react-i18next';

import { STEP_LABELS } from './labels';

const STATES = { done: 'done', current: 'current', todo: 'todo' } as const;

function stepState(step: number, current: number) {
  if (step < current) return STATES.done;
  return step === current ? STATES.current : STATES.todo;
}

/** 1 "Ladda upp" · 2 "Mappa kolumner" · 3 "Granska" · 4 "Importera". */
export function Stepper({ current }: { current: number }) {
  const { t } = useTranslation();
  return (
    <nav aria-label={t('imports.wizard.stepsLabel')}>
      <ol className="import-stepper">
        {STEP_LABELS.map((key, index) => {
          const step = index + 1;
          const state = stepState(step, current);
          return (
            <li
              key={key}
              className={`import-stepper__step import-stepper__step--${state}`}
              aria-current={step === current ? 'step' : undefined}
            >
              <span className="import-stepper__number" aria-hidden="true">
                {step}
              </span>
              {t(key)}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
