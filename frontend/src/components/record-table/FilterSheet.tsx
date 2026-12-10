import type { RefObject } from 'react';
import { useTranslation } from 'react-i18next';

import type { EntityField } from '@/api/meta';
import { Sheet } from '@/components/shell/Sheet';
import type { FilterItem, SortItem } from '@/lib/filters';

import { FilterBar } from './FilterBar';
import { SortMenu } from './SortMenu';

interface FilterSheetProps {
  fields: EntityField[];
  filters: FilterItem[];
  sorts: SortItem[];
  /** The board has no sort (#45): filters only. */
  showSort: boolean;
  onFiltersChange: (filters: FilterItem[]) => void;
  onSortsChange: (sorts: SortItem[]) => void;
  onClose: () => void;
  returnFocusTo?: RefObject<HTMLElement | null>;
}

/**
 * **Filter och sortering** on a phone (#132): the table's own filter and sort controls in
 * a bottom sheet. Every change applies at once, exactly as on a desktop, so the saved
 * view shows its unsaved badge and **Uppdatera vy** saves it.
 */
export function FilterSheet({
  fields,
  filters,
  sorts,
  showSort,
  onFiltersChange,
  onSortsChange,
  onClose,
  returnFocusTo,
}: FilterSheetProps) {
  const { t } = useTranslation();
  return (
    <Sheet
      title={t('mobile.filterAndSort')}
      onClose={onClose}
      returnFocusTo={returnFocusTo}
      footer={
        <button type="button" className="button button--primary" onClick={onClose}>
          {t('mobile.showResults')}
        </button>
      }
    >
      <div className="filter-sheet">
        <FilterBar fields={fields} filters={filters} onChange={onFiltersChange} />
        {showSort && <SortMenu fields={fields} sorts={sorts} onChange={onSortsChange} />}
      </div>
    </Sheet>
  );
}
