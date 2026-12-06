import logging
import threading

from django.conf import settings
from django.db import close_old_connections

logger = logging.getLogger(__name__)


def is_async_mode_enabled(override: bool | None = None) -> bool:
    if override is not None:
        return bool(override)
    mode = getattr(settings, 'ASYNC_TASK_MODE', 'sync').strip().lower()
    return mode == 'thread'


def dispatch_background_task(func, *args, async_override: bool | None = None, **kwargs):
    """Run a task synchronously or in a daemon thread with proper DB connection cleanup.

    Designed as a clean seam so deployments can swap in Celery / Huey / Django-Q2
    without changing view contracts (202 Accepted + polling GET endpoint).
    """
    if not is_async_mode_enabled(async_override):
        return func(*args, **kwargs)

    def _runner():
        close_old_connections()
        try:
            func(*args, **kwargs)
        except Exception:
            logger.exception('Background task %s failed.', getattr(func, '__name__', repr(func)))
        finally:
            close_old_connections()

    worker = threading.Thread(target=_runner, daemon=True)
    worker.start()
    return worker
