"""Shared CapSolver helpers.

Uses capsolver-python library for supported task types (reCAPTCHA, hCaptcha).
Falls back to raw API for unsupported types (Turnstile, AntiCloudflare).
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx
from capsolver_python import HCaptchaTask, RecaptchaV2Task

from app.settings import settings

logger = logging.getLogger(__name__)

CAPSOLVER_API: str = "https://api.capsolver.com"


def solve_recaptcha_v2(website_url: str, website_key: str) -> dict[str, Any] | None:
    solver = RecaptchaV2Task(client_key=settings.capsolver_api_key)
    solver.disable_proxy()
    try:
        task_id = solver.create_task(website_url=website_url, website_key=website_key)
        solution: dict[str, Any] | None = solver.join_task_result(task_id, maximum_time=90)
        if solution:
            logger.info(f"capsolver.recaptcha_solved task_id={task_id}")
        return solution
    except Exception as e:
        logger.warning(f"capsolver.recaptcha_error: {e}")
        return None


def solve_hcaptcha(website_url: str, website_key: str) -> dict[str, Any] | None:
    solver = HCaptchaTask(client_key=settings.capsolver_api_key)
    solver.disable_proxy()
    try:
        task_id = solver.create_task(website_url=website_url, website_key=website_key)
        solution: dict[str, Any] | None = solver.join_task_result(task_id, maximum_time=90)
        if solution:
            logger.info(f"capsolver.hcaptcha_solved task_id={task_id}")
        return solution
    except Exception as e:
        logger.warning(f"capsolver.hcaptcha_error: {e}")
        return None


def create_and_poll(task: dict[str, Any]) -> dict[str, Any] | None:
    """Raw API fallback for task types not supported by capsolver-python (Turnstile, AntiCloudflare)."""

    with httpx.Client(timeout=60) as client:
        resp = client.post(
            f"{CAPSOLVER_API}/createTask",
            json={"clientKey": settings.capsolver_api_key, "task": task},
        )
        data: dict[str, Any] = resp.json()
        if data.get("errorId"):
            logger.warning(f"capsolver.create_task_error error={data.get('errorDescription')}")
            return None

        task_id = data.get("taskId")
        if not task_id:
            return None

        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            time.sleep(2)
            result = client.post(
                f"{CAPSOLVER_API}/getTaskResult",
                json={"clientKey": settings.capsolver_api_key, "taskId": task_id},
            )
            result_data: dict[str, Any] = result.json()
            status = result_data.get("status")
            if status == "ready":
                logger.info(f"capsolver.solved task_id={task_id}")
                return result_data.get("solution")
            if status == "failed":
                logger.warning(f"capsolver.failed task_id={task_id} error={result_data.get('errorDescription')}")
                return None

        logger.warning(f"capsolver.timeout task_id={task_id}")
        return None
