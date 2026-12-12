import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { fetchMergePreview, type MergeEntity, mergeRecords, relationTotal } from '@/api/merge';
import { fieldLabelText, useEntityFields } from '@/api/meta';
import { fetchRecord } from '@/api/patchRecord';
import type { RecordRow } from '@/api/records';
import { useToast } from '@/components/toast/Toast';
import { SettingsDialog } from '@/features/settings/SettingsDialog';
import { ApiError } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

import { problem } from './problem';
import { shownValue } from './valueText';

import './dedupe.css';

const RECORD_PATHS = { company: '/companies', person: '/people' } as const;
const SURVIVOR = 'survivor';
const SIDES = [SURVIVOR, 'merged'] as const;

export function recordName(entity: MergeEntity, row: RecordRow | undefined): string {
  if (!row) return '';
  if (entity === 'company') return String(row.name ?? '');
  const full = row.full_name ?? [row.first_name, row.last_name].filter(Boolean).join(' ');
  return String(full || row.primary_email || '');
}

interface MergeDialogProps {
  entity: MergeEntity;
  aId: string;
  bId: string;
  onCancel: () => void;
  /** After a merge; by default the dialog navigates to the survivor. */
  onMerged?: (survivorId: string) => void;
}

/**
 * "Slå ihop" (#63): which record stays, which value to keep for each field that differs,
 * what moves over, then the merge (#62). The other record keeps its history and can be
 * brought back for 30 days from "Sammanslagna poster".
 */
export function MergeDialog({ entity, aId, bId, onCancel, onMerged }: MergeDialogProps) {
  const { t } = useTranslation();
  const translate = t as unknown as (key: string) => string;
  const { organization } = useOrg();
  const slug = organization.slug;
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const toast = useToast();
  const nameId = useId();
  const preview = useQuery({
    queryKey: ['org', slug, 'merge-preview', entity, aId, bId],
    queryFn: () => fetchMergePreview(slug, entity, aId, bId),
    retry: false,
    gcTime: 0,
  });
  const records = useQuery({
    queryKey: ['org', slug, 'merge-records', entity, aId, bId],
    queryFn: async () => {
      const [a, b] = await Promise.all([
        fetchRecord(slug, entity, aId),
        fetchRecord(slug, entity, bId),
      ]);
      return { [aId]: a, [bId]: b } as Record<string, RecordRow>;
    },
    retry: false,
    gcTime: 0,
  });
  const meta = useEntityFields(entity);
  const [survivorChoice, setSurvivorChoice] = useState<string | null>(null);
  const [choices, setChoices] = useState<Record<string, 'survivor' | 'merged'>>({});
  const [confirmOrgNumbers, setConfirmOrgNumbers] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const survivorId = survivorChoice ?? preview.data?.default_survivor_id ?? aId;
  const mergedId = survivorId === aId ? bId : aId;
  const rows = records.data;
  const survivor = rows?.[survivorId];
  const merged = rows?.[mergedId];
  const fields = new Map((meta.data?.fields ?? []).map((field) => [field.name, field]));
  const differing = preview.data?.differing_fields ?? [];
  const orgNumbersDiffer =
    entity === 'company' &&
    Boolean(survivor?.org_number) &&
    Boolean(merged?.org_number) &&
    survivor?.org_number !== merged?.org_number;
  const moving = relationTotal(preview.data?.impact[mergedId]);
  const loading = preview.isPending || records.isPending;
  const failed = preview.error ?? records.error;

  async function submit() {
    if (!preview.data) return;
    setBusy(true);
    setError(null);
    try {
      const result = await mergeRecords(slug, {
        entity_type: entity,
        survivor_id: survivorId,
        merged_id: mergedId,
        field_choices: Object.fromEntries(
          differing.map((field) => [field, choices[field] ?? 'survivor']),
        ),
        expected_updated_at: preview.data.updated_at,
        ...(orgNumbersDiffer ? { confirm_different_org_numbers: true } : {}),
      });
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['org', slug, 'records'] }),
        queryClient.invalidateQueries({ queryKey: ['org', slug, 'record', entity] }),
        queryClient.invalidateQueries({ queryKey: ['org', slug, 'duplicate-pairs'] }),
        queryClient.invalidateQueries({ queryKey: ['org', slug, 'merge-operations'] }),
        queryClient.invalidateQueries({ queryKey: ['org', slug, 'timeline'] }),
      ]);
      toast({ message: t('dedupe.merge.done') });
      if (onMerged) onMerged(result.survivor_id);
      else void navigate(orgPath(slug, `${RECORD_PATHS[entity]}/${result.survivor_id}`));
    } catch (err) {
      if (err instanceof ApiError && err.code === 'stale_write') {
        // Someone changed one of them meanwhile: show the fresh values, choose again.
        setError(t('dedupe.merge.changed'));
        setChoices({});
        await Promise.all([preview.refetch(), records.refetch()]);
      } else {
        setError(problem(err));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <SettingsDialog
      title={t('dedupe.merge.title')}
      confirmLabel={t('dedupe.merge.confirm')}
      busy={busy}
      invalid={loading || Boolean(failed) || (orgNumbersDiffer && !confirmOrgNumbers)}
      onConfirm={() => void submit()}
      onCancel={onCancel}
    >
      {loading && <p>{t('dedupe.loading')}</p>}
      {failed && <p role="alert">{problem(failed)}</p>}
      {rows && preview.data && (
        <div className="merge-dialog">
          <fieldset className="merge-dialog__survivor">
            <legend id={nameId}>{t('dedupe.merge.keep')}</legend>
            {[aId, bId].map((id) => (
              <label key={id} className="merge-dialog__option">
                <input
                  type="radio"
                  name="survivor"
                  value={id}
                  checked={survivorId === id}
                  onChange={() => {
                    setSurvivorChoice(id);
                    setChoices({});
                  }}
                />
                <span>
                  <strong>{recordName(entity, rows[id])}</strong>
                  <span className="merge-dialog__muted">
                    {t('dedupe.merge.relations', {
                      count: relationTotal(preview.data.impact[id]),
                    })}
                  </span>
                </span>
              </label>
            ))}
          </fieldset>

          {differing.length > 0 ? (
            <table className="merge-dialog__fields">
              <caption>{t('dedupe.merge.fieldsCaption')}</caption>
              <thead>
                <tr>
                  <th scope="col">{t('dedupe.merge.field')}</th>
                  <th scope="col">{recordName(entity, survivor)}</th>
                  <th scope="col">{recordName(entity, merged)}</th>
                </tr>
              </thead>
              <tbody>
                {differing.map((name) => {
                  const field = fields.get(name);
                  const label = field ? fieldLabelText(field, translate) : name;
                  const pick = choices[name] ?? SURVIVOR;
                  return (
                    <tr key={name}>
                      <th scope="row">{label}</th>
                      {SIDES.map((side) => (
                        <td key={side}>
                          <label className="merge-dialog__option">
                            <input
                              type="radio"
                              name={`field-${name}`}
                              aria-label={t('dedupe.merge.keepValue', {
                                field: label,
                                record: recordName(entity, side === 'survivor' ? survivor : merged),
                              })}
                              checked={pick === side}
                              onChange={() => setChoices((old) => ({ ...old, [name]: side }))}
                            />
                            <span>
                              {shownValue(
                                side === 'survivor' ? survivor : merged,
                                name,
                                field,
                                translate,
                              )}
                            </span>
                          </label>
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : (
            <p>{t('dedupe.merge.noDifferences')}</p>
          )}

          <p className="merge-dialog__impact">
            {t('dedupe.merge.impact', {
              count: moving,
              from: recordName(entity, merged),
              to: recordName(entity, survivor),
            })}
          </p>
          <p className="merge-dialog__muted">{t('dedupe.merge.undoHint')}</p>

          {orgNumbersDiffer && (
            <label className="merge-dialog__warning">
              <input
                type="checkbox"
                checked={confirmOrgNumbers}
                onChange={(event) => setConfirmOrgNumbers(event.target.checked)}
              />
              <span>
                {t('dedupe.merge.differentOrgNumbers', {
                  a: String(survivor?.org_number ?? ''),
                  b: String(merged?.org_number ?? ''),
                })}
              </span>
            </label>
          )}
          {error && <p role="alert">{error}</p>}
        </div>
      )}
    </SettingsDialog>
  );
}
