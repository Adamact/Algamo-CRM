-- The reason a member gave when they skipped a follow-up or ended a sequence (#91:
-- "Anledning"), shown on the timeline next to who did it. Separate from `note`, which is
-- the member's own note on an open follow-up. Runs as crm_owner.

alter table follow_ups
    add column resolution_note text
        constraint follow_ups_resolution_note_length check (length(resolution_note) <= 500);
