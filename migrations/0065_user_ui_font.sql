-- "Typsnitt" under Inställningar → Utseende: the font the user's interface is drawn in.
-- Per user, like `locale`, so it follows the user across devices and organizations.
-- Only system font stacks exist (no web fonts); the keys map to CSS in
-- frontend/src/styles/tokens.css and to crm.auth.preferences.UI_FONTS. Global table (no
-- RLS). Docs: docs/architecture/appearance.md.

alter table users
    add column ui_font text not null default 'system'
        constraint users_ui_font check (ui_font in ('system', 'serif', 'rounded', 'legible', 'mono'));
