"""Helpers to enqueue Celery tasks and retrieve typed results."""

from __future__ import annotations

import hashlib
import logging
import time
import uuid
from typing import TypeVar, overload

from celery.result import AsyncResult
from pydantic import BaseModel

from app.pipeline.agents.extractor import ExtractionBatch
from app.pipeline.llm import ModelEnum

T = TypeVar("T", bound=BaseModel)

logger = logging.getLogger(__name__)


def scrape_task_id(url: str) -> str:
    return "scrape:" + hashlib.sha256(url.encode()).hexdigest()[:24]


def enqueue_scrape(
    url: str,
    *,
    use_proxy: bool = False,
    use_headless: bool = True,
    block_images: bool = True,
    block_styles: bool = False,
    max_retry: int = 3,
    skip_cdp: bool = False,
    priority: int = 50,
) -> str:
    """Enqueue a scrape_pages task for a single URL."""
    from app.pipeline.scrape_tasks import scrape_pages

    task_id = f"scrape_batch:{uuid.uuid4().hex[:24]}"
    scrape_pages.apply_async(
        kwargs={
            "urls": [url],
            "use_proxy": use_proxy,
            "use_headless": use_headless,
            "block_images": block_images,
            "block_styles": block_styles,
            "max_retry": max_retry,
            "skip_cdp": skip_cdp,
        },
        task_id=task_id,
        priority=priority,
        queue="scrape",
    )
    return task_id


def enqueue_scrape_batch(
    urls: list[str],
    *,
    use_proxy: bool = False,
    use_headless: bool = False,
    block_images: bool = True,
    block_styles: bool = False,
    max_retry: int = 3,
    skip_cdp: bool = False,
    timeout: int | None = None,
    extra_headers: dict[str, str] | None = None,
    priority: int = 50,
) -> str:
    """Enqueue a scrape_pages task for a batch of URLs."""
    from app.pipeline.scrape_tasks import scrape_pages

    task_id = f"scrape_batch:{uuid.uuid4().hex[:24]}"
    kwargs: dict[str, object] = {
        "urls": urls,
        "use_proxy": use_proxy,
        "use_headless": use_headless,
        "block_images": block_images,
        "block_styles": block_styles,
        "max_retry": max_retry,
        "skip_cdp": skip_cdp,
        "enqueued_at": time.time(),
    }
    if timeout is not None:
        kwargs["timeout"] = timeout
    if extra_headers is not None:
        kwargs["extra_headers"] = extra_headers
    scrape_pages.apply_async(
        kwargs=kwargs,
        task_id=task_id,
        priority=priority,
        queue="scrape",
    )
    return task_id


def enqueue_batch_extraction(
    batch: ExtractionBatch,
    prompt: str,
    models: list[ModelEnum],
    schema: dict[str, object] | None = None,
    *,
    priority: int = 50,
) -> str:
    """Enqueue a batch extraction task for multiple URLs."""
    from app.pipeline.tasks import run_batch_extraction

    batch_pages = [{"url": p.url, "markdown": p.markdown, "token_count": p.token_count} for p in batch.pages]
    result = run_batch_extraction.apply_async(
        kwargs={
            "batch_pages": batch_pages,
            "prompt": prompt,
            "schema": schema,
            "models": models,
        },
        priority=priority,
    )
    return result.id


@overload
def get_task_result(task_id: str) -> dict[str, str | int | float | bool | None]: ...


@overload
def get_task_result(task_id: str, model: type[T]) -> T: ...


def get_task_result(
    task_id: str,
    model: type[T] | None = None,
) -> T | dict[str, str | int | float | bool | None]:
    """Retrieve a completed Celery task result, optionally validating into a Pydantic model."""
    from app.pipeline.worker import agents_app, scraper_app

    for app in (scraper_app, agents_app):
        ar: AsyncResult[dict[str, str | int | float | bool | None]] = AsyncResult(task_id, app=app)
        if ar.ready():
            raw = ar.get(propagate=True, disable_sync_subtasks=False)
            if model is not None:
                return model.model_validate(raw)
            return raw
    raise RuntimeError(f"Task {task_id} not found or not ready")


def is_task_ready(task_id: str) -> bool:
    """Check if a Celery task has completed (success or failure)."""
    from app.pipeline.worker import agents_app, scraper_app

    for app in (scraper_app, agents_app):
        ar: AsyncResult[dict[str, str | int | float | bool | None]] = AsyncResult(task_id, app=app)
        if ar.ready():
            return True
    return False


def is_task_lost(task_id: str) -> bool:
    """Check if a task is truly lost — PENDING in result backend and not in any queue."""
    from app.pipeline.worker import agents_app, scraper_app

    for app in (scraper_app, agents_app):
        ar: AsyncResult[dict[str, str | int | float | bool | None]] = AsyncResult(task_id, app=app)
        if ar.state != "PENDING":
            return False

    return True
