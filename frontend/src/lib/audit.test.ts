import { describe, expect, it } from 'vitest';

import { auditActionLabel } from '@/lib/audit';

describe('auditActionLabel', () => {
  it.each([
    ['member.invited', 'Bjöd in medlem'],
    ['member.role_changed', 'Ändrade roll'],
    ['member.handover', 'Överlämnade ansvar'],
    ['records.exported', 'Exporterade data'],
    ['gdpr.history_redacted', 'Raderade personuppgifter (GDPR)'],
    ['http.request', 'Ändringsanrop'],
  ])('%s -> %s', (action, label) => {
    expect(auditActionLabel(action)).toBe(label);
  });

  it('shows an unknown action as its code', () => {
    expect(auditActionLabel('future.action')).toBe('future.action');
  });
});
