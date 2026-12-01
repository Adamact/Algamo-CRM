import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { useToast } from '@/components/toast/Toast';
import { fetchMailAccount, mailAccountKey } from '@/features/mail/api';
import { api, ApiError } from '@/lib/api';
import { orgPath, useOrg } from '@/org/useOrg';

interface FolderEntry {
  id: string;
  name: string;
  parent_id: string | null;
  well_known: string | null;
  locked: boolean;
  selected: boolean;
}

interface FolderTree {
  folders: FolderEntry[];
  missing: string[];
  max_extra: number;
}

const foldersKey = (slug: string) => ['org', slug, 'mail', 'folders'] as const;

function FolderList({
  folders,
  parentId,
  chosen,
  onToggle,
}: {
  folders: FolderEntry[];
  parentId: string | null;
  chosen: Set<string>;
  onToggle: (id: string, on: boolean) => void;
}) {
  const children = folders.filter((f) => f.parent_id === parentId);
  if (children.length === 0) return null;
  return (
    <ul className="mail-settings__folders">
      {children.map((folder) => (
        <li key={folder.id}>
          <label className="mail-settings__toggle">
            <input
              type="checkbox"
              checked={folder.locked || chosen.has(folder.id)}
              disabled={folder.locked}
              onChange={(event) => onToggle(folder.id, event.target.checked)}
            />
            {folder.name}
          </label>
          <FolderList folders={folders} parentId={folder.id} chosen={chosen} onToggle={onToggle} />
        </li>
      ))}
    </ul>
  );
}

function FolderPicker({ tree }: { tree: FolderTree }) {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [chosen, setChosen] = useState(
    () => new Set(tree.folders.filter((f) => f.selected && !f.locked).map((f) => f.id)),
  );
  const [error, setError] = useState<string | null>(null);
  const known = new Set(tree.folders.map((f) => f.id));
  // A folder whose parent is hidden (or deeper than the tree) shows at the top.
  const folders = tree.folders.map((f) =>
    f.parent_id && !known.has(f.parent_id) ? { ...f, parent_id: null } : f,
  );
  const tooMany = chosen.size > tree.max_extra;
  const save = useMutation({
    mutationFn: () =>
      api<FolderTree>(orgPath(organization.slug, '/mail/folders'), {
        method: 'PUT',
        json: { folder_ids: [...chosen] },
      }),
    onSuccess: (data) => {
      queryClient.setQueryData(foldersKey(organization.slug), data);
      setError(null);
      toast({ message: t('mail.folders.saved') });
    },
    onError: (caught) =>
      setError(
        caught instanceof ApiError && caught.code === 'too_many_folders'
          ? t('mail.folders.tooMany', { count: tree.max_extra })
          : t('mail.folders.failed'),
      ),
  });

  function toggle(id: string, on: boolean) {
    setChosen((current) => {
      const next = new Set(current);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  return (
    <>
      {tree.missing.map((name) => (
        <p key={name} className="mail-settings__error" role="status">
          {t('mail.folders.missing', { name })}
        </p>
      ))}
      <FolderList folders={folders} parentId={null} chosen={chosen} onToggle={toggle} />
      {(tooMany || error) && (
        <p className="mail-settings__error" role="alert">
          {tooMany ? t('mail.folders.tooMany', { count: tree.max_extra }) : error}
        </p>
      )}
      <button
        type="button"
        className="button"
        disabled={tooMany || save.isPending}
        onClick={() => save.mutate()}
      >
        {t('mail.folders.save')}
      </button>
    </>
  );
}

/**
 * Synka även dessa mappar (#83): folders Outlook rules file replies into. Inbox and Sent
 * Items are always synced; at most 10 more.
 */
export function FoldersSection() {
  const { t } = useTranslation();
  const { organization } = useOrg();
  const titleId = useId();
  const card = useQuery({
    queryKey: mailAccountKey(organization.slug),
    queryFn: () => fetchMailAccount(organization.slug),
  });
  const connected = card.data?.state === 'connected';
  const tree = useQuery({
    queryKey: foldersKey(organization.slug),
    queryFn: () => api<FolderTree>(orgPath(organization.slug, '/mail/folders')),
    enabled: connected,
    retry: false,
  });
  if (!connected) return null;
  return (
    <section className="mail-settings__card" aria-labelledby={titleId}>
      <h2 id={titleId}>{t('mail.folders.title')}</h2>
      <p className="mail-settings__hint">{t('mail.folders.help')}</p>
      {tree.isPending && <p>{t('common.loading')}</p>}
      {tree.isError && <p role="alert">{t('mail.folders.failed')}</p>}
      {tree.data && <FolderPicker tree={tree.data} />}
    </section>
  );
}
