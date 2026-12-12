import { useSortable } from '@dnd-kit/sortable';
import { GripVertical } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';

import type { BoardColumn } from '@/api/dealsBoard';
import type { Deal } from '@/api/deals';
import { recordUrl } from '@/api/patchRecord';
import { DoNotContactBadge } from '@/components/contacts/DoNotContactBadge';
import { SuppressedBadge } from '@/features/newsletter/NewsletterStatusChip';
import { QuoteStatusBadge } from '@/components/quotes/quoteDisplay';
import { Avatar } from '@/components/shell/Avatar';
import { formatShortDate } from '@/lib/dates';
import { formatAmount } from '@/lib/money';
import { useOrg } from '@/org/useOrg';

import { cardFieldsFor } from './cardFields';
import { daysSince, isOverdue } from './moveLogic';
import { intlLocale } from '@/i18n/locale';

/** The card menu's icon (a symbol, not text). */
const MENU_ICON = '⋯';

export interface CardProps {
  deal: Deal;
  pipelineKind: string;
  today: string;
  /** Stages for `Flytta till steg`; undefined: no menu (Läsare). */
  moveTargets?: BoardColumn['stage'][];
  onMoveTo?: (stageId: string) => void;
  /** The menu button reads "Flytta till…" instead of the ⋯ icon (phones, #132). */
  labelledMenu?: boolean;
}

const DAY_MONTH = () =>
  new Intl.DateTimeFormat(intlLocale(), {
    day: 'numeric',
    month: 'short',
    timeZone: 'UTC',
  });

/**
 * Nästa uppföljning (#93): "Följ upp 4 dec", red when overdue; an open deal without one
 * says "Ingen uppföljning" in grey. Won and lost deals need no next step.
 */
function FollowUpChip({ deal, today }: { deal: Deal; today: string }) {
  const { t } = useTranslation();
  const next = deal.next_follow_up_date ?? null;
  if (next === null) {
    if (deal.stage.category !== 'open') return null;
    return (
      <div className="kanban-card__follow-up kanban-card__follow-up--none">
        {t('kanban.noFollowUp')}
      </div>
    );
  }
  const late = next < today;
  return (
    <div
      className={
        late ? 'kanban-card__follow-up kanban-card__follow-up--late' : 'kanban-card__follow-up'
      }
    >
      {t('kanban.followUp', {
        date: DAY_MONTH()
          .format(new Date(`${next}T00:00:00Z`))
          .replace(/\./g, ''),
      })}
    </div>
  );
}

/** The card body: name, company, value, expected close, owner and days in the stage. */
export function DealCardBody({
  deal,
  pipelineKind,
  today,
  moveTargets,
  onMoveTo,
  labelledMenu = false,
}: CardProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const [menuOpen, setMenuOpen] = useState(false);
  const days = daysSince(deal.stage_changed_at);
  const overdue = isOverdue(deal, today);

  return (
    <>
      <div className="kanban-card__top">
        <Link className="kanban-card__name" to={recordUrl(organization.slug, 'deal', deal.id)}>
          {deal.name}
        </Link>
        {moveTargets && onMoveTo && (
          <span className="kanban-card__menu">
            <button
              type="button"
              className={
                labelledMenu
                  ? 'kanban-card__menu-button kanban-card__menu-button--labelled'
                  : 'kanban-card__menu-button'
              }
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label={
                labelledMenu
                  ? t('mobile.moveToFor', { name: deal.name })
                  : t('kanban.cardMenu', { name: deal.name })
              }
              onPointerDown={(event) => event.stopPropagation()}
              onKeyDown={(event) => event.stopPropagation()}
              onClick={() => setMenuOpen((open) => !open)}
            >
              {labelledMenu ? t('mobile.moveTo') : MENU_ICON}
            </button>
            {menuOpen && (
              <ul className="kanban-card__menu-list" role="menu" aria-label={t('kanban.moveTo')}>
                {moveTargets
                  .filter((stage) => stage.id !== deal.stage_id)
                  .map((stage) => (
                    <li key={stage.id} role="none">
                      <button
                        type="button"
                        role="menuitem"
                        onPointerDown={(event) => event.stopPropagation()}
                        onKeyDown={(event) => event.stopPropagation()}
                        onClick={() => {
                          setMenuOpen(false);
                          onMoveTo(stage.id);
                        }}
                      >
                        {t('kanban.moveToStage', { stage: stage.name })}
                      </button>
                    </li>
                  ))}
              </ul>
            )}
          </span>
        )}
      </div>
      {deal.company?.name && <div className="kanban-card__company">{deal.company.name}</div>}
      {(deal.primary_contact?.do_not_contact || deal.primary_contact?.newsletter_suppressed) && (
        <div className="kanban-card__company">
          {deal.primary_contact.name}
          {deal.primary_contact.do_not_contact && <DoNotContactBadge />}
          {deal.primary_contact.newsletter_suppressed && <SuppressedBadge />}
        </div>
      )}
      <div className="kanban-card__meta">
        {deal.amount_minor !== null && (
          <span>{formatAmount(deal.amount_minor, deal.currency, deal.amount_interval)}</span>
        )}
        {deal.expected_close_date && (
          <span
            className={overdue ? 'kanban-card__overdue' : undefined}
            title={t('kanban.expectedClose')}
          >
            {formatShortDate(deal.expected_close_date)}
          </span>
        )}
      </div>
      {deal.latest_quote && (
        <div className="kanban-card__quote">
          <span className="visually-hidden">{t('kanban.latestQuote')}</span>
          <QuoteStatusBadge status={deal.latest_quote.status} />
          <span>{deal.latest_quote.quote_number}</span>
          {deal.latest_quote.amount_minor !== null && (
            <span>
              {formatAmount(
                deal.latest_quote.amount_minor,
                deal.latest_quote.currency,
                deal.latest_quote.billing_period,
              )}
            </span>
          )}
        </div>
      )}
      <FollowUpChip deal={deal} today={today} />
      {cardFieldsFor(pipelineKind).map((Field, i) => (
        <div key={i} className="kanban-card__extra">
          <Field deal={deal} />
        </div>
      ))}
      <div className="kanban-card__bottom">
        <span className="kanban-card__days">{t('kanban.daysInStage', { count: days })}</span>
        {deal.owner && (
          <span title={deal.owner.name}>
            <Avatar name={deal.owner.name} />
          </span>
        )}
      </div>
    </>
  );
}

/** A card that can be dragged (writers; on a touch screen after a long press). */
export function SortableDealCard(props: CardProps) {
  const { t } = useTranslation();
  const {
    attributes,
    listeners,
    setNodeRef,
    setActivatorNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({
    id: props.deal.id,
    data: { stageId: props.deal.stage_id },
    attributes: { roleDescription: t('kanban.a11y.roleDescription') },
  });
  return (
    <li
      ref={setNodeRef}
      className={`kanban-card${isDragging ? ' kanban-card--dragging' : ''}`}
      style={{
        transform: transform ? `translate3d(${transform.x}px, ${transform.y}px, 0)` : undefined,
        transition,
      }}
      {...listeners}
    >
      {/* Keyboards and screen readers lift the card from this handle, so the card stays a
          list item with its own links and menu, not a button around them (WCAG 4.1.2).
          Shown when focused; a pointer or a long press drags the whole card. */}
      <button
        ref={setActivatorNodeRef}
        type="button"
        className="kanban-card__handle"
        {...attributes}
        aria-label={t('kanban.a11y.handle', { name: props.deal.name })}
      >
        <GripVertical aria-hidden="true" size={16} />
      </button>
      <DealCardBody {...props} />
    </li>
  );
}

/** A card without dragging: Läsare. */
export function StaticDealCard(props: CardProps) {
  return (
    <li className="kanban-card">
      <DealCardBody {...props} />
    </li>
  );
}
