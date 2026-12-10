"""What caused the changes of a transaction, for field history (#18, #60).

    await set_history_context(
        conn,
        source="import",
        source_ref=str(batch_id),
        detail={"file_name": "kunder_2024.xlsx", "sheet_name": None, "row_number": 14},
        actor_type="import",
        user_id=importing_user_id,
    )

The history trigger (`crm_track_changes`, migrations 0006 and 0055) reads `app.actor_type`,
`app.user_id`, `app.source`, `app.source_ref` and `app.source_detail` from the
transaction. `org_tx` / `system_tx` (#16) set the first three; this helper overrides them
and sets the cause for the rest of the transaction (`set_config(..., true)`), or until it
is called again, so one transaction can attribute each row's writes to its own file row.
The import (#60), undo (#61) and merge (#62) use it. Never put a cell value in `detail`
beyond what the history already holds: it is metadata (file, sheet, row number).
"""

import json
from collections.abc import Mapping
from typing import Any, Literal
from uuid import UUID

from crm.tenant.tx import Connection, Source

HistoryActorType = Literal["user", "system", "import", "integration", "support"]

# One round trip; an empty actor or user keeps the transaction's own.
_SET = """
select set_config('app.source', %(source)s, true),
       set_config('app.source_ref', %(source_ref)s, true),
       set_config('app.source_detail', %(detail)s, true),
       set_config('app.actor_type',
           coalesce(%(actor_type)s, current_setting('app.actor_type', true)), true),
       set_config('app.user_id',
           coalesce(%(user_id)s, current_setting('app.user_id', true)), true)
"""


async def set_history_context(
    conn: Connection,
    *,
    source: Source,
    source_ref: str | None = None,
    detail: Mapping[str, Any] | None = None,
    actor_type: HistoryActorType | None = None,
    user_id: UUID | None = None,
) -> None:
    """Attribute the transaction's next writes (history and audit) to this cause."""
    await conn.execute(
        _SET,
        {
            "source": source,
            "source_ref": source_ref or "",
            "detail": json.dumps(dict(detail), ensure_ascii=False, default=str) if detail else "",
            "actor_type": actor_type,
            "user_id": str(user_id) if user_id is not None else None,
        },
    )


async def clear_history_context(conn: Connection) -> None:
    """Forget the cause (keeps actor and source)."""
    await conn.execute(
        "select set_config('app.source_ref', '', true), set_config('app.source_detail', '', true)"
    )
