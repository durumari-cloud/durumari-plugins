"""Raw material on work logs (durumari-cloud/durumari#230): read, delete, who reads it.

Raw material is uploaded only by the desktop app of the person who turned it on; these
tools never upload. `private` material is read by its uploader only.
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from mcp.types import CallToolResult
from pydantic import Field

Ref = Annotated[str, Field(min_length=1, max_length=128)]
Id = Annotated[str, Field(min_length=1, max_length=36, pattern=r"^[A-Za-z0-9-]+$")]

TITLES = {
    "durumari_work_log_raw_read": "Read a work log's raw material",
    "durumari_work_log_raw_manage": "Manage a work log's raw material",
}


def register_work_log_raw_tools(
    targeted: Any, register: Any, safe: Callable[[Callable[[], dict[str, Any]]], CallToolResult]
) -> None:
    def durumari_work_log_raw_read(
        view: Annotated[
            Literal["records", "items", "policy"],
            Field(
                description="records: which raw records exist on the work log (no content); "
                "items: one record's items, a page at a time; policy: whether the space "
                "accepts raw uploads."
            ),
        ] = "records",
        work_log_id: Id | None = None,
        raw_id: Id | None = None,
        after: Annotated[int, Field(ge=0)] = 0,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Read the conversation, tool and diff text a person chose to upload for an
        execution. private material is readable by its uploader only; every items read is
        recorded (who and when, not what). Follow next_after for the next page."""
        body = {"view": view, "work_log_id": work_log_id, "raw_id": raw_id, "after": after}
        return safe(
            lambda: targeted(project_ref, target_project_id).work_log_raw(
                "read", {key: value for key, value in body.items() if value is not None}
            )
        )

    def durumari_work_log_raw_manage(
        action: Annotated[
            Literal["delete", "delete_mine", "visibility", "set_policy"],
            Field(
                description="delete: one record (its uploader or a space owner); "
                "delete_mine: all the caller's records in the space; visibility: the "
                "uploader sets private or space; set_policy: a space owner allows or "
                "refuses raw uploads."
            ),
        ],
        raw_id: Id | None = None,
        visibility: Literal["private", "space"] | None = None,
        allowed: bool | None = None,
        project_ref: Ref | None = None,
        target_project_id: Ref | None = None,
    ) -> CallToolResult:
        """Delete raw material at once (no restore; the work log stays), change who reads
        it, or switch raw uploads for the space. Only on a person's request."""
        body = {"raw_id": raw_id, "visibility": visibility, "allowed": allowed}
        return safe(
            lambda: targeted(project_ref, target_project_id).work_log_raw(
                action, {key: value for key, value in body.items() if value is not None}
            )
        )

    register(durumari_work_log_raw_read, read=True, title=TITLES["durumari_work_log_raw_read"])
    register(
        durumari_work_log_raw_manage,
        read=False,
        destructive=True,
        title=TITLES["durumari_work_log_raw_manage"],
    )
