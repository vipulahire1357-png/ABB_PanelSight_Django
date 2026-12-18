"""One host-wide worker, one engine and fair admission for both job types."""

import asyncio

from asgiref.sync import sync_to_async

from apps.inspections.engine_adapter import inspect_acquisition_async
from apps.inspections.jobs import (
    attempt_context,
    claim_device_attempt,
    finish_device_attempt,
    recover_device_processing,
)
from apps.inspections.submissions import inspection_live_config
from apps.references.generation import claim_attempt, live_config, recover_processing
from apps.references.worker import process_claimed, worker_lock
from inspection_engine import InferenceOptions, InspectionEngine


def db(function):
    return sync_to_async(function, thread_sensitive=True)


def unified_config(*, references, inspections):
    if not references and not inspections:
        raise ValueError("Enable an approved reference or inspection live workflow before starting the worker.")
    config = inspection_live_config() if inspections else live_config()
    return config.model_copy(update={"concurrency": config.concurrency.model_copy(
        update={"max_retries": 0, "retry_ambiguous": False})})


async def process_device_claimed(engine, attempt_id, inspector=inspect_acquisition_async):
    try:
        user, acquisition_id, sequence = await db(attempt_context)(attempt_id)
        artifacts = await inspector(user, acquisition_id, purpose="inspection", engine=engine,
                                    panel_attempt_id=attempt_id, request_id=str(attempt_id),
                                    options=InferenceOptions(purpose="inspection", cache_bypass=sequence > 1))
        error = artifacts.result.error
        await db(finish_device_attempt)(attempt_id, artifacts.result, artifacts.annotated_png,
                                        code=error.code if error else "untrusted_provider",
                                        unknown=bool(error and error.ambiguous_outcome))
    except asyncio.CancelledError:
        await asyncio.shield(db(finish_device_attempt)(attempt_id, code="worker_cancelled", unknown=True))
        raise
    except Exception:
        # A failure after dispatch can be ambiguous. An operator must reconcile before retry.
        await db(finish_device_attempt)(attempt_id, code="worker_interrupted", unknown=True)


async def run_unified(config, *, references, inspections, once=False, poll_seconds=2, engine_factory=InspectionEngine):
    """Caller must hold the same host lock used by the legacy reference worker."""
    await db(recover_processing)()
    await db(recover_device_processing)()
    tasks = set()
    prefer_reference = True
    limit = config.concurrency.max_concurrent_images
    try:
        async with engine_factory(config) as engine:
            try:
                while True:
                    while len(tasks) < limit:
                        order = ("reference", "device") if prefer_reference else ("device", "reference")
                        for kind in order:
                            if kind == "reference" and references:
                                ident = await db(claim_attempt)()
                            elif kind == "device" and inspections:
                                ident = await db(claim_device_attempt)()
                            else:
                                continue
                            if ident:
                                work = process_claimed(engine, ident) if kind == "reference" else (
                                    process_device_claimed(engine, ident))
                                tasks.add(asyncio.create_task(work))
                                prefer_reference = kind != "reference"
                                break
                        else:
                            break
                    if not tasks:
                        if once:
                            return
                        await asyncio.sleep(poll_seconds)
                        continue
                    done, tasks = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
            finally:
                for task in tasks:
                    task.cancel()
                if tasks:
                    await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        # Claims interrupted before their coroutine started also need reconciliation.
        await db(recover_processing)()
        await db(recover_device_processing)()


__all__ = ["process_device_claimed", "run_unified", "unified_config", "worker_lock"]
