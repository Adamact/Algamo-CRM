-- What caused a change, beyond its source (#60): the import batch, merge or undo, and
-- details such as the file and row. Runs as crm_owner.
--
-- `source_ref` and `source_detail` default to the transaction settings `app.source_ref`
-- and `app.source_detail` (crm.history.context.set_history_context). A column default is
-- evaluated in the inserting transaction, so crm_track_changes() fills both columns without
-- being replaced, and every writer that never sets them keeps writing NULL, as before.
-- Rows written before this migration have NULL in both.
--
-- 0055 is also used by two open branches (#96 notifications, #119 quotes): whichever
-- merges later renumbers (migration numbers must be contiguous).

alter table record_events
    add column source_ref text
        default nullif(current_setting('app.source_ref', true), ''),
    add column source_detail jsonb
        default nullif(current_setting('app.source_detail', true), '')::jsonb;

comment on column record_events.source_ref is
    'What caused the change, e.g. the import batch id (app.source_ref); NULL when unset.';
comment on column record_events.source_detail is
    'Details of the cause, e.g. {"file_name", "sheet_name", "row_number"} for an import.';
