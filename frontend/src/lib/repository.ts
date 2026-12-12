/** The CRM's repository is public: documents the app links to are read there. */
export const REPOSITORY_BLOB = 'https://github.com/Adamact/Algamo-CRM/blob/main';

/** A file in the repository, e.g. `docs/integrations/webhooks.md#verifying-a-delivery`. */
export function repositoryFileUrl(path: string): string {
  return `${REPOSITORY_BLOB}/${path.replace(/^\/+/, '')}`;
}
