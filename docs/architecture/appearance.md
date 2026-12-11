# Utseende: the user's font

Every user picks the font the whole app is drawn in under **Inställningar → Utseende**. The choice belongs to the person, not the organization: it is stored on their account and follows them to every device and every organization they are a member of.

## The fonts

System font stacks only. No web fonts, no external assets, no new dependencies (see [CONTRIBUTING.md](../../CONTRIBUTING.md)). Each key is a `--font-stack-<key>` custom property in `frontend/src/styles/tokens.css`.

| Key | Label | Stack (first installed font wins) |
|:--|:--|:--|
| `system` (default) | Standard | `system-ui`, `-apple-system`, Segoe UI, Roboto, Helvetica Neue, Arial, Noto Sans |
| `serif` | Klassisk | Charter, Bitstream Charter, Sitka Text, Cambria, Georgia, `serif` |
| `rounded` | Rundad | `ui-rounded`, SF Pro Rounded, Hiragino Maru Gothic ProN, Quicksand, Comfortaa, Manjari, Calibri, Segoe UI |
| `legible` | Lättläst | Verdana, Tahoma, DejaVu Sans |
| `mono` | Jämnbred | the `--font-mono` stack: `ui-monospace`, Cascadia Mono, SF Mono, Menlo, Consolas |

Windows has no rounded system font, so `rounded` falls back to Calibri there; it is truly rounded only in Safari (`ui-rounded`) and on macOS.

The keys live in four places that must agree, checked by `tests/unit/test_ui_fonts.py`: `crm.auth.preferences.UI_FONTS`, the CHECK constraint `users_ui_font` (migration 0064), the CSS in `tokens.css` and `UI_FONTS` in `frontend/src/lib/uiFont.ts`. To add a font, change all four in one PR (a new migration replaces the constraint) and add its labels under `appearance.font` in `sv.json`.

## How it is applied

- Everything is drawn with `var(--font-sans)` (`styles/base.css`). `document.documentElement.dataset.font = key` selects `:root[data-font='<key>']`, which points `--font-sans` at that key's stack. `system` needs no override.
- **No flash on load:** the last font is kept in `localStorage` (`crm.uiFont`) and `main.tsx` sets `data-font` from it before the first render.
- **The account wins:** once `GET /api/auth/session` has loaded, `RequireSession` applies `user.ui_font` (and remembers it on the device). A user who changes font on their laptop gets it on their phone at the next session load.
- **Saving:** picking an option applies it at once, then sends `PUT /api/me/preferences`. If that fails, the page goes back to the saved font and shows the error.

## API

```
GET /api/auth/session        → {"user": {..., "ui_font": "system"}, ...}
PUT /api/me/preferences      {"ui_font": "serif"}  →  200 {"ui_font": "serif"}
```

- Only the signed-in user's own row is changed; there is no user id in the path or body. Signed out: 401 `unauthorized`.
- An unknown key: 422 `invalid_field` with `field: "ui_font"`, `reason: "invalid"` (shown as "Det typsnittet finns inte"). A missing field: 422 `validation_error`.
- Audit: the middleware writes the `http.request` row for every PUT; an actual change also writes a platform-level `user.preferences_updated` row with `{"changed": {"ui_font": {"from": "system", "to": "serif"}}}` (option keys only).
- The value is part of the user's GDPR register extract (`users` profile).
