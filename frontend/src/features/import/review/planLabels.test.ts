import { describe, expect, it } from 'vitest';

import type { StagedRow, StagedRowIssue } from '@/api/imports';
import i18n from '@/i18n';

import { issueMessage } from './issueLabels';
import { planChip, planSummaryText } from './planLabels';

const t = i18n.t.bind(i18n);
const HERE = { file: 'kontakter.csv', sheet: null };

function row(patch: Partial<StagedRow>): StagedRow {
  return {
    id: 'r1',
    batch_id: 'b1',
    source_id: 's1',
    source_row_number: 7,
    entity_type: 'company',
    group_key: 's1:7',
    values: {},
    issues: [],
    status: 'valid',
    planned_action: null,
    updated_at: '2026-12-08T10:00:00Z',
    ...patch,
  };
}

const duplicate = (file: string, sheet: string | null): StagedRowIssue => ({
  field: '',
  code: 'in_batch_duplicate',
  severity: 'info',
  params: { row: 12, file, sheet },
});

describe('planChip', () => {
  it('names the record an update or restore targets', () => {
    const record = { id: 'c1', name: 'Exempel Grossisten AB', deleted: false };
    expect(planChip(row({ planned_action: 'update', match_record: record }), t)).toEqual({
      text: 'Uppdaterar: Exempel Grossisten AB',
      tone: 'update',
      record: { id: 'c1', name: 'Exempel Grossisten AB' },
    });
    expect(
      planChip(row({ planned_action: 'restore_and_update', match_record: record }), t).text,
    ).toBe('Återställs från papperskorgen: Exempel Grossisten AB');
    expect(planChip(row({ planned_action: 'create' }), t).text).toBe('Ny');
    expect(planChip(row({ planned_action: 'create', match_reason: 'stub' }), t).text).toBe(
      'Skapas automatiskt',
    );
  });

  it('says which row a duplicate is skipped for, with its file when it is another', () => {
    const skip = { planned_action: 'skip' as const, match_reason: 'in_batch' };
    expect(
      planChip(row({ ...skip, issues: [duplicate('kontakter.csv', null)] }), t, HERE).text,
    ).toBe('Hoppas över (dubblett av rad 12)');
    expect(
      planChip(row({ ...skip, issues: [duplicate('kunder_2023.xlsx', 'Blad1')] }), t, HERE).text,
    ).toBe('Hoppas över (dubblett av kunder_2023.xlsx › Blad1 › rad 12)');
    expect(planChip(row({ planned_action: 'skip', match_reason: 'deleted' }), t).text).toBe(
      'Hoppas över (finns i papperskorgen)',
    );
  });

  it('marks a row that waits for the user', () => {
    const ambiguous: StagedRowIssue = {
      field: '',
      code: 'ambiguous_match',
      severity: 'error',
      params: {
        candidates: [
          { id: 'a', name: 'A AB' },
          { id: 'b', name: 'B AB' },
        ],
      },
    };
    expect(planChip(row({ status: 'error', issues: [ambiguous] }), t)).toMatchObject({
      text: 'Väntar på ditt val',
      tone: 'blocked',
    });
    expect(issueMessage(ambiguous, t)).toBe(
      'Matchar flera befintliga poster (A AB, B AB). Välj vilken som ska uppdateras under Åtgärd.',
    );
  });
});

describe('planner issue messages', () => {
  it('shows both values of a conflict and the other row', () => {
    expect(
      issueMessage(
        {
          field: 'phone',
          code: 'in_batch_conflict',
          severity: 'error',
          params: { other: '+46701740605', row: 2, file: 'kontakter.csv', sheet: null },
        },
        t,
        HERE,
      ),
    ).toBe(
      'Annat värde än på rad 2: ”+46701740605”. Ändra värdet, uteslut raden eller välj en annan åtgärd.',
    );
    expect(
      issueMessage(
        {
          field: '',
          code: 'possible_duplicate',
          severity: 'warning',
          params: { record_id: 'c1', name: 'Exempel Grossisten AB' },
        },
        t,
      ),
    ).toBe('Möjlig dubblett av Exempel Grossisten AB.');
    expect(
      issueMessage(
        {
          field: 'company_name',
          code: 'company_not_found',
          severity: 'warning',
          params: { name: 'Okänt Bolag AB' },
        },
        t,
      ),
    ).toBe('Hittade ingen kund ”Okänt Bolag AB” – kontaktpersonen importeras utan företag.');
  });

  it('sums the plan', () => {
    expect(
      planSummaryText(
        {
          by_action: { create: 12, update: 3, restore_and_update: 1, skip: 4 },
          blocked: 0,
          stubs: 0,
        },
        t,
        String,
      ),
    ).toBe('12 nya, 3 uppdateras, 1 återställs, 4 hoppas över');
  });
});
