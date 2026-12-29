"""Keep request-owned capacity reserved while a worker thread is running."""

from collections.abc import Callable
from typing import TypeVar

import anyio

_Result = TypeVar("_Result")


async def run_request_worker(
    call: Callable[[], _Result], *, limiter: anyio.CapacityLimiter | None = None
) -> _Result:
    result: _Result
    error: BaseException | None = None

    async def run() -> None:
        nonlocal result, error
        try:
            result = await anyio.to_thread.run_sync(call, limiter=limiter, abandon_on_cancel=False)
        # Preserve exceptions for the gateway's normal error handlers.
        except (Exception, anyio.get_cancelled_exc_class()) as exc:  # noqa: BLE001
            error = exc

    # A direct asyncio Task.cancel() bypasses CancelScope shielding in the request
    # task. The task group joins the child, which stays shielded once work starts.
    async with anyio.create_task_group() as group:
        group.start_soon(run)

    await anyio.lowlevel.checkpoint_if_cancelled()
    if error is not None:
        raise error
    return result
