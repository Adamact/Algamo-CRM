import { useQueryClient } from '@tanstack/react-query';
import { useId, useState, useRef } from 'react';
import { useTranslation } from 'react-i18next';

import {
  type BulkAction,
  type BulkEntity,
  type BulkResult,
  type BulkSelection,
  runBulk,
  undoBulk,
} from '@/api/bulk';
import { useFocusTrap } from '@/lib/useFocusTrap';
import { usePipelines } from '@/api/deals';
import { useAssignableMembers } from '@/api/members';
import { useEntityFields } from '@/api/meta';
import type { Tag } from '@/api/tags';
import { useToast } from '@/components/toast/Toast';
import { BatchDraftsButton } from '@/features/batch-outreach/BatchDraftsButton';
import { TagPicker } from '@/features/companies/TagPicker';
import { MergeDialog } from '@/features/dedupe/MergeDialog';
import { ApiError } from '@/lib/api';
import { errorMessage } from '@/lib/errors';
import { useOrg } from '@/org/useOrg';
import { usePermission } from '@/org/usePermission';

import '@/components/records/records.css';

const UNDO_MS = 10_000;
const STATUS_FIELD: Partial<Record<BulkEntity, string>> = {
  company: 'status',
  person: 'outreach_status',
  sponsor_obligation: 'status',
};
const ACTIONS: Record<BulkEntity, BulkAction[]> = {
  company: ['set_owner', 'set_status', 'add_tags', 'remove_tags', 'delete'],
  person: ['set_owner', 'set_status', 'add_tags', 'remove_tags', 'delete'],
  deal: ['set_owner', 'move_stage', 'delete'],
  sponsor_obligation: ['set_owner', 'set_status', 'delete'],
};
const LABELS = {
  set_owner: 'bulk.actions.set_owner',
  set_status: 'bulk.actions.set_status',
  add_tags: 'bulk.actions.add_tags',
  remove_tags: 'bulk.actions.remove_tags',
  move_stage: 'bulk.actions.move_stage',
  delete: 'bulk.actions.delete',
  restore_values: 'bulk.actions.set_owner',
} as const satisfies Record<BulkAction, string>;
const ENTITY_COUNT = {
  company: 'bulk.entities.company',
  person: 'bulk.entities.person',
  deal: 'bulk.entities.deal',
  sponsor_obligation: 'bulk.entities.sponsor_obligation',
} as const;

interface BulkActionBarProps {
  entity: BulkEntity;
  count: number;
  selection: BulkSelection;
  /** The pipelines of the ticked deals; null when unknown ("alla som matchar"). */
  pipelineIds: string[] | null;
  onClear: () => void;
  /** "Exportera markerade" (#64), for members who may export. */
  onExport?: () => void;
}

/**
 * The sticky bar while rows are ticked (#44): "{n} markerade", "Avmarkera" and the
 * entity's actions. Each action opens a small dialog; owner, status, stage and tag
 * changes can be undone from the toast for 10 s.
 */
export function BulkActionBar({
  entity,
  count,
  selection,
  pipelineIds,
  onClear,
  onExport,
}: BulkActionBarProps) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const canDelete = usePermission('records.delete');
  const canWrite = usePermission('records.write');
  const [merging, setMerging] = useState(false);
  // "Slå ihop" (#63): exactly two ticked companies or contacts.
  const pair =
    (entity === 'company' || entity === 'person') &&
    'ids' in selection &&
    selection.ids.length === 2
      ? selection.ids
      : null;
  const [action, setAction] = useState<BulkAction | null>(null);
  const [busy, setBusy] = useState(false);
  const singlePipeline = pipelineIds !== null && new Set(pipelineIds).size === 1;

  async function refresh() {
    await Promise.all(
      ['records', 'companies', 'people', 'deals', 'tags'].map((key) =>
        queryClient.invalidateQueries({ queryKey: ['org', organization.slug, key] }),
      ),
    );
  }

  async function run(chosen: BulkAction, params: Record<string, unknown>) {
    setBusy(true);
    try {
      const result: BulkResult = await runBulk(
        organization.slug,
        entity,
        chosen,
        selection,
        params,
      );
      setAction(null);
      onClear();
      await refresh();
      const undo = result.undo;
      toast({
        message: t('bulk.done', { count: result.updated }),
        duration: undo ? UNDO_MS : undefined,
        action: undo
          ? {
              label: t('bulk.undo'),
              onClick: async () => {
                const back = await undoBulk(organization.slug, undo);
                await refresh();
                toast({
                  message: back.skipped
                    ? t('bulk.undoSkipped', { count: back.skipped })
                    : t('bulk.undone', { count: back.updated }),
                });
              },
            }
          : undefined,
      });
    } catch (caught) {
      toast({ message: caught instanceof ApiError ? errorMessage(caught) : t('errors.generic') });
    } finally {
      setBusy(false);
    }
  }

  const actions = ACTIONS[entity].filter((a) => a !== 'delete' || canDelete);

  return (
    <div className="bulk-bar" role="region" aria-label={t('bulk.region')}>
      <span className="bulk-bar__count">{t('bulk.selected', { count })}</span>
      <button type="button" className="button button--link" onClick={onClear}>
        {t('bulk.clear')}
      </button>
      <span className="bulk-bar__actions">
        {actions.map((a) => {
          const disabled = busy || (a === 'move_stage' && !singlePipeline);
          return (
            <button
              key={a}
              type="button"
              className={a === 'delete' ? 'button button--danger' : 'button'}
              disabled={disabled}
              title={a === 'move_stage' && !singlePipeline ? t('bulk.onePipeline') : undefined}
              onClick={() => setAction(a)}
            >
              {t(LABELS[a])}
            </button>
          );
        })}
        {onExport && (
          <button type="button" className="button" disabled={busy} onClick={onExport}>
            {t('export.selected')}
          </button>
        )}
        {(entity === 'company' || entity === 'person') && (
          <BatchDraftsButton
            source={{ entity, selection }}
            label={t('batchOutreach.entry.selection')}
          />
        )}
        {pair && canWrite && canDelete && (
          <button type="button" className="button" onClick={() => setMerging(true)}>
            {t('dedupe.merge.action')}
          </button>
        )}
      </span>
      {merging && pair?.[0] && pair[1] && (entity === 'company' || entity === 'person') && (
        <MergeDialog
          entity={entity}
          aId={pair[0]}
          bId={pair[1]}
          onCancel={() => setMerging(false)}
        />
      )}
      {action && (
        <BulkDialog
          entity={entity}
          action={action}
          count={count}
          pipelineId={singlePipeline ? (pipelineIds?.[0] ?? null) : null}
          busy={busy}
          entityCount={t(ENTITY_COUNT[entity], { count })}
          onCancel={() => setAction(null)}
          onConfirm={(params) => void run(action, params)}
        />
      )}
    </div>
  );
}

interface BulkDialogProps {
  entity: BulkEntity;
  action: BulkAction;
  count: number;
  pipelineId: string | null;
  busy: boolean;
  entityCount: string;
  onCancel: () => void;
  onConfirm: (params: Record<string, unknown>) => void;
}

/** The parameters of one bulk action, and the confirmation. */
function BulkDialog({
  entity,
  action,
  count,
  pipelineId,
  busy,
  entityCount,
  onCancel,
  onConfirm,
}: BulkDialogProps) {
  const dialogPanel = useRef<HTMLFormElement>(null);
  // Focus inside, Tab kept in, Esc closes (#286).
  useFocusTrap(dialogPanel, true, onCancel);
  const { t } = useTranslation();
  const titleId = useId();
  const fieldId = useId();
  const members = useAssignableMembers({ enabled: action === 'set_owner' });
  const meta = useEntityFields(entity);
  const pipelines = usePipelines();
  const [owner, setOwner] = useState('');
  const [related, setRelated] = useState(false);
  const [status, setStatus] = useState('');
  const [tags, setTags] = useState<Tag[]>([]);
  const [stage, setStage] = useState('');
  const [reason, setReason] = useState('');

  const statusField = STATUS_FIELD[entity];
  const statusOptions = (
    meta.data?.fields.find((f) => f.name === statusField)?.options ?? []
  ).filter((o) => o.is_active);
  const stages = pipelines.data?.find((p) => p.id === pipelineId)?.stages ?? [];
  const chosenStage = stages.find((s) => s.id === stage);

  let params: Record<string, unknown> | null = null;
  if (action === 'set_owner') {
    params = {
      user_id: owner || null,
      ...(entity === 'company' && related ? { include_related: true } : {}),
    };
  } else if (action === 'set_status') {
    params = status ? { value: status } : null;
  } else if (action === 'add_tags' || action === 'remove_tags') {
    params = tags.length ? { tag_ids: tags.map((tag) => tag.id) } : null;
  } else if (action === 'move_stage') {
    params = stage
      ? {
          stage_id: stage,
          ...(chosenStage?.category === 'lost' && reason.trim()
            ? { lost_reason: reason.trim() }
            : {}),
        }
      : null;
  } else if (action === 'delete') {
    params = {};
  }

  return (
    <div className="dialog-backdrop">
      <form
        ref={dialogPanel}
        className="dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onSubmit={(event) => {
          event.preventDefault();
          if (params) onConfirm(params);
        }}
      >
        <h2 id={titleId}>
          {action === 'delete'
            ? t('bulk.deleteTitle', { what: entityCount })
            : t('bulk.dialogTitle', { action: t(LABELS[action]), count })}
        </h2>
        {action === 'delete' && <p>{t('bulk.deleteText')}</p>}
        {action === 'set_owner' && (
          <>
            <label htmlFor={fieldId}>{t('bulk.owner')}</label>
            <select id={fieldId} value={owner} onChange={(event) => setOwner(event.target.value)}>
              <option value="">{t('bulk.noOwner')}</option>
              {(members.data ?? []).map((member) => (
                <option key={member.id} value={member.id}>
                  {member.name}
                </option>
              ))}
            </select>
            {entity === 'company' && (
              <label className="bulk-dialog__check">
                <input
                  type="checkbox"
                  checked={related}
                  onChange={(event) => setRelated(event.target.checked)}
                />{' '}
                {t('bulk.includeRelated')}
              </label>
            )}
          </>
        )}
        {action === 'set_status' && (
          <>
            <label htmlFor={fieldId}>{t('bulk.status')}</label>
            <select id={fieldId} value={status} onChange={(event) => setStatus(event.target.value)}>
              <option value="">{t('bulk.choose')}</option>
              {statusOptions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label ?? (option.label_key ? t(option.label_key as never) : option.value)}
                </option>
              ))}
            </select>
          </>
        )}
        {(action === 'add_tags' || action === 'remove_tags') && (
          <TagPicker label={t('bulk.tags')} value={tags} onChange={setTags} />
        )}
        {action === 'move_stage' && (
          <>
            <label htmlFor={fieldId}>{t('bulk.stage')}</label>
            <select id={fieldId} value={stage} onChange={(event) => setStage(event.target.value)}>
              <option value="">{t('bulk.choose')}</option>
              {stages.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
            {chosenStage?.category === 'lost' && (
              <>
                <label htmlFor={`${fieldId}-reason`}>{t('bulk.lostReason')}</label>
                <textarea
                  id={`${fieldId}-reason`}
                  rows={2}
                  value={reason}
                  onChange={(event) => setReason(event.target.value)}
                />
              </>
            )}
          </>
        )}
        <div className="dialog__actions">
          <button type="button" className="button" onClick={onCancel}>
            {t('bulk.cancel')}
          </button>
          <button
            type="submit"
            className={action === 'delete' ? 'button button--danger' : 'button button--primary'}
            disabled={busy || params === null}
          >
            {action === 'delete' ? t('bulk.actions.delete') : t('bulk.apply')}
          </button>
        </div>
      </form>
    </div>
  );
}
