import { Star } from 'lucide-react';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import { type FavoriteTarget, useFavoriteActions, useFavorites } from '@/api/favorites';

/** The star in a record page header (#43): Lägg till i / Ta bort från favoriter. */
export function FavoriteStar({
  targetType,
  targetId,
}: {
  targetType: FavoriteTarget;
  targetId: string;
}) {
  const { t } = useTranslation();
  const favorites = useFavorites();
  const actions = useFavoriteActions();
  const [busy, setBusy] = useState(false);
  const favorite = favorites.data?.find(
    (f) => f.target_type === targetType && f.target_id === targetId,
  );
  const label = favorite ? t('favorites.remove') : t('favorites.add');

  async function toggle() {
    setBusy(true);
    try {
      if (favorite) await actions.remove(favorite.id);
      else await actions.add(targetType, targetId);
    } finally {
      setBusy(false);
    }
  }

  return (
    <button
      type="button"
      className="icon-button favorite-star"
      aria-pressed={Boolean(favorite)}
      aria-label={label}
      title={label}
      disabled={busy || favorites.isPending}
      onClick={() => void toggle()}
    >
      <Star aria-hidden="true" size={18} fill={favorite ? 'currentColor' : 'none'} />
    </button>
  );
}
