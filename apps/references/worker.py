"""Single-host admission lock and bounded shared-engine generation worker."""

import asyncio
import os
from contextlib import contextmanager

from asgiref.sync import sync_to_async

from apps.inspections.engine_adapter import inspect_acquisition_async
from inspection_engine import InferenceOptions, InspectionEngine

from .evidence import root_path
from .generation import (
    attempt_context,
    claim_attempt,
    finish_attempt,
    live_config,
    recover_processing,
)


class WorkerBusy(RuntimeError):
    pass


@contextmanager
def worker_lock():
    root = root_path()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / ".inference.lock"
    if path.resolve() != path:
        raise WorkerBusy("Invalid inference lock location.")
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                stream.seek(0)
                if path.stat().st_size == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise WorkerBusy("Another inference worker or live operator command is running.") from None
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def worker_config():
    config = live_config()
    # A durable attempt never automatically repeats a primary paid request.
    return config.model_copy(update={"concurrency": config.concurrency.model_copy(
        update={"max_retries": 0, "retry_ambiguous": False})})


async def process_one(engine, inspector=inspect_acquisition_async):
    def db(fn):
        return sync_to_async(fn, thread_sensitive=True)
    attempt_id = await db(claim_attempt)()
    if attempt_id is None:
        return False
    await process_claimed(engine, attempt_id, inspector=inspector)
    return True


async def process_claimed(engine, attempt_id, inspector=inspect_acquisition_async):
    def db(fn):
        return sync_to_async(fn, thread_sensitive=True)
    try:
        user, draft_id, acquisition_id, bypass = await db(attempt_context)(attempt_id)
        artifacts = await inspector(user, acquisition_id, purpose="golden_reference", engine=engine,
                                    promoted_draft_id=draft_id, request_id=str(attempt_id),
                                    options=InferenceOptions(purpose="golden_reference", cache_bypass=bypass))
        error = artifacts.result.error
        await db(finish_attempt)(attempt_id, artifacts.result, artifacts.annotated_png,
                                 code=error.code if error else "untrusted_provider",
                                 unknown=bool(error and error.ambiguous_outcome))
    except asyncio.CancelledError:
        await asyncio.shield(db(finish_attempt)(attempt_id, code="worker_cancelled", unknown=True))
        raise
    except Exception:
        # A failure after dispatch may have reached the gateway. Never retry it automatically.
        await db(finish_attempt)(attempt_id, code="worker_interrupted", unknown=True)


async def run_worker(config, *, once=False, poll_seconds=2):
    await sync_to_async(recover_processing, thread_sensitive=True)()
    async with InspectionEngine(config) as engine:
        while True:
            processed = await process_one(engine)
            if not processed:
                if once:
                    return
                await asyncio.sleep(poll_seconds)
