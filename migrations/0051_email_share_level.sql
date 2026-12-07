-- How much of a member's synced email the other members of an organization see (#80):
-- `metadata` (sender, recipients, date), `subject` (also the subject line) or `full`
-- (the whole message). Chosen per mailbox link, so the same mailbox can share differently
-- in two organizations; the owner always sees everything. Applied at read time by
-- crm.mail.repo.email_viewer, so a change applies to already synced mail too. The history
-- trigger on mail_account_org_links records every change. Runs as crm_owner.

alter table mail_account_org_links
    add column share_level text not null default 'subject'
        constraint mail_account_org_links_share_level check (
            share_level in ('metadata', 'subject', 'full')
        );
