import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router';

import { fetchOnboarding, onboardingKey, restoreOnboarding } from '@/api/onboarding';
import { usePermission } from '@/org/usePermission';
import { orgPath, useOrg } from '@/org/useOrg';

/** "Visa Kom igång igen" under Allmänt, while the card is dismissed (#29). */
export function RestoreKomIgang() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const canUpdate = usePermission('org.settings.update');
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const key = onboardingKey(organization.slug);
  const onboarding = useQuery({
    queryKey: key,
    queryFn: () => fetchOnboarding(organization.slug),
    enabled: canUpdate,
    staleTime: 0,
  });
  const restore = useMutation({
    mutationFn: () => restoreOnboarding(organization.slug),
    onSuccess: async (data) => {
      queryClient.setQueryData(key, data);
      await navigate(orgPath(organization.slug, '/follow-ups'));
    },
  });

  if (!canUpdate || !onboarding.data?.dismissed) return null;
  return (
    <button
      type="button"
      className="button"
      disabled={restore.isPending}
      onClick={() => restore.mutate()}
    >
      {t('onboarding.restore')}
    </button>
  );
}
