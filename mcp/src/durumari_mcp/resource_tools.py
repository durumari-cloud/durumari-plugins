"""Human browser tasks with content-free, recoverable results for every MCP host."""

from collections.abc import Callable
from typing import Annotated, Any

from mcp.types import CallToolResult
from pydantic import Field


def register_resource_tools(
    resources: Callable[[str, dict[str, Any]], dict[str, Any]],
    register: Any,
) -> None:
    from durumari_mcp.cloud_protocol import Reference, safe

    def durumari_resource_status(
        task_ref: Reference,
        wait_seconds: Annotated[int, Field(ge=0, le=15, strict=True)] = 0,
    ) -> CallToolResult:
        """Recover a resource browser task's safe result with a bounded wait.

        A completed result contains verified IDs/revisions/counts, never source
        bodies, file bytes or secret values. Pending, canceled and expired are
        distinct states. After switching space, recover the original task's
        receipt; do not retry a mutation against the new target.
        """
        return safe(
            lambda: resources(
                "status",
                {
                    "task_ref": task_ref,
                    "wait_seconds": wait_seconds,
                },
            )
        )

    register(
        durumari_resource_status,
        title="Check a resource browser result",
        read=True,
        required_scopes=["context:read"],
    )
