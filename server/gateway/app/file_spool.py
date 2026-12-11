"""Private disk-backed staging for browser uploads."""
import errno
import tempfile
from contextlib import asynccontextmanager
import anyio


# A browser upload can cause a worker to call the native upload API before its
# own request returns. Separate pools allow those callbacks to make progress.
_browser_slots = anyio.CapacityLimiter(3)


def spool_status(exc):
    return 507 if exc.errno in (errno.ENOSPC, getattr(errno, 'EDQUOT', -1)) else 503


@asynccontextmanager
async def temporary_transfer():
    async with _browser_slots:
        with tempfile.TemporaryFile(mode='w+b') as stream:
            yield stream
