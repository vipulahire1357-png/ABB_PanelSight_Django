"""Development server worker, awakened only by an explicit queued action."""

import asyncio
import atexit
import logging
import threading

from asgiref.sync import sync_to_async
from django.conf import settings
from django.db import connections

logger = logging.getLogger(__name__)
_guard = threading.Lock()
_stopping = threading.Event()
_enabled = False
_thread = None
_loop = None
_task = None
_registered = False


def enable_local_worker():
    global _enabled, _registered
    if not settings.LOCAL_INFERENCE_AUTOSTART:
        return
    with _guard:
        _enabled = True
        _stopping.clear()
        if not _registered:
            atexit.register(stop_local_worker)
            _registered = True


def local_worker_available():
    return _enabled


async def _run():
    global _loop, _task
    from apps.inspections.worker import run_unified, unified_config

    references = settings.REFERENCE_LIVE_ENABLED
    inspections = settings.INSPECTION_LIVE_ENABLED
    config = unified_config(references=references, inspections=inspections)
    loop = asyncio.get_running_loop()
    task = asyncio.create_task(run_unified(config, references=references, inspections=inspections))
    with _guard:
        _loop, _task = loop, task
        if _stopping.is_set():
            task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        with _guard:
            _loop, _task = None, None
        await sync_to_async(connections.close_all, thread_sensitive=True)()


def _worker_main():
    from apps.references.worker import WorkerBusy, worker_lock

    while not _stopping.is_set():
        try:
            with worker_lock():
                asyncio.run(_run())
            return
        except WorkerBusy:
            # A separately started worker owns the same host lock.
            _stopping.wait(2)
        except Exception as exc:
            logger.error("Local inference worker stopped (%s).", type(exc).__name__)
            return


def wake_local_worker():
    """Called after a user-authorized queue action commits. Never starts on startup."""
    global _thread
    with _guard:
        if not _enabled or _stopping.is_set() or (_thread and _thread.is_alive()):
            return
        _thread = threading.Thread(target=_worker_main, name="panelsight-inference", daemon=True)
        _thread.start()


def stop_local_worker():
    global _enabled
    with _guard:
        _enabled = False
        _stopping.set()
        thread = _thread
        if _loop and _task:
            _loop.call_soon_threadsafe(_task.cancel)
    if thread and thread is not threading.current_thread():
        thread.join(timeout=8)
