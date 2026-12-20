"""Celery worker configuration with RabbitMQ priority queues."""

from __future__ import annotations

import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import structlog
from celery import Celery, signals
from kombu import Exchange, Queue
from prometheus_client import CollectorRegistry, generate_latest, multiprocess

from app.settings import settings

logger = logging.getLogger(__name__)

# Shared Celery config for RabbitMQ broker with priority support
_COMMON_CONFIG: dict[str, object] = {
    "broker_url": settings.rabbitmq_url,
    "result_backend": settings.redis_url,
    "accept_content": ["json"],
    "task_serializer": "json",
    "result_serializer": "json",
    "result_expires": 1 * 24 * 3600,  # 1 day
    "task_acks_late": True,
    "task_reject_on_worker_lost": True,
    "worker_send_task_events": True,
    "task_send_sent_event": True,
    "broker_transport_options": {
        "priority_steps": list(range(10)),
        "sep": ".",
        "queue_order_strategy": "priority",
    },
}

# Priority queues with x-max-priority
_scrape_exchange = Exchange("scrape", type="direct")
_agent_exchange = Exchange("agent", type="direct")
_admin_exchange = Exchange("admin", type="direct")
_session_exchange = Exchange("browser-session", type="direct")

SCRAPE_QUEUE = Queue(
    "scrape",
    exchange=_scrape_exchange,
    routing_key="scrape",
    queue_arguments={"x-max-priority": 100},
)
AGENT_QUEUE = Queue(
    "agent",
    exchange=_agent_exchange,
    routing_key="agent",
    queue_arguments={"x-max-priority": 100},
)
ADMIN_QUEUE = Queue(
    "admin",
    exchange=_admin_exchange,
    routing_key="admin",
    queue_arguments={"x-max-priority": 100},
)
SESSION_QUEUE = Queue(
    "browser-session",
    exchange=_session_exchange,
    routing_key="browser-session",
    queue_arguments={"x-max-priority": 100},
)


scraper_app = Celery("scraper", include=["app.pipeline.scrape_tasks"])
scraper_app.config_from_object(_COMMON_CONFIG)
scraper_app.conf.update(
    task_queues=[SCRAPE_QUEUE],
    task_default_queue="scrape",
    task_default_exchange="scrape",
    task_default_routing_key="scrape",
    worker_pool="prefork",
    worker_concurrency=1,
    worker_max_tasks_per_child=100,
    worker_prefetch_multiplier=1,
    task_routes={
        "app.pipeline.scrape_tasks.scrape_pages": {"queue": "scrape"},
    },
    broker_connection_retry_on_startup=True,
    visibility_timeout=settings.scrape_task_timeout_sec,
)


# Browser-session worker: holds long-lived Camoufox/Foxbridge tabs on behalf
# of remote clients. Threads pool (one thread per live session), separate queue
# so it does not contend with the prefork scrape worker.
sessions_app = Celery("sessions", include=["app.pipeline.browser_session_task"])
sessions_app.config_from_object(_COMMON_CONFIG)
sessions_app.conf.update(
    task_queues=[SESSION_QUEUE],
    task_default_queue="browser-session",
    task_default_exchange="browser-session",
    task_default_routing_key="browser-session",
    worker_pool="threads",
    worker_concurrency=int(os.environ.get("SESSION_WORKER_CONCURRENCY", "5")),
    worker_prefetch_multiplier=1,
    task_routes={
        "app.pipeline.browser_session_task.open_browser_session": {
            "queue": "browser-session",
        },
    },
    broker_connection_retry_on_startup=True,
)


agents_app = Celery("agents", include=["app.pipeline.tasks"])
agents_app.config_from_object(_COMMON_CONFIG)
agents_app.conf.update(
    task_queues=[AGENT_QUEUE, ADMIN_QUEUE, SCRAPE_QUEUE],
    task_default_queue="agent",
    task_default_exchange="agent",
    task_default_routing_key="agent",
    worker_pool="threads",
    worker_concurrency=50,
    worker_prefetch_multiplier=1,
    task_routes={
        "app.pipeline.tasks.run_batch_extraction": {"queue": "agent"},
        "app.pipeline.tasks.start_graph": {"queue": "admin"},
        "app.pipeline.tasks.tick_graph": {"queue": "admin"},
        "app.pipeline.tasks.recover_stale_ticks": {"queue": "admin"},
        "app.pipeline.scrape_tasks.scrape_pages": {"queue": "scrape"},
    },
    beat_schedule={
        "recover-stale-ticks": {
            "task": "app.pipeline.tasks.recover_stale_ticks",
            "schedule": 30.0,
            "options": {"queue": "admin", "priority": 0},
        },
    },
    broker_connection_retry_on_startup=True,
    visibility_timeout=settings.agent_task_timeout_sec + 50,
)


@signals.task_prerun.connect
def task_prerun_handler(
    sender: object, task_id: str, task: object, args: tuple[object, ...], kwargs: dict[str, object], **kw: object
) -> None:
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(task_id=task_id, task_name=getattr(task, "name", ""))


@signals.task_postrun.connect
def task_postrun_handler(
    sender: object,
    task_id: str,
    task: object,
    args: tuple[object, ...],
    kwargs: dict[str, object],
    retval: object,
    state: str,
    **kw: object,
) -> None:
    from app.db import close_sync_session

    close_sync_session()
    structlog.contextvars.clear_contextvars()


@signals.task_retry.connect
def task_retry_handler(sender: object, request: object, reason: object, einfo: object, **kw: object) -> None:
    logger.warning(f"Task {getattr(sender, 'name', '')}[{getattr(request, 'id', '')}] retrying: {reason}")


@signals.worker_ready.connect
def worker_ready_handler(sender: object, **kw: object) -> None:
    _start_metrics_server()


class MetricsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path != "/metrics":
            self.send_response(404)
            self.end_headers()
            return
        mp_dir = os.environ.get("PROMETHEUS_MULTIPROC_DIR")
        if mp_dir:
            registry = CollectorRegistry()
            multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
            data = generate_latest(registry)
        else:
            data = generate_latest()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        pass


def _start_metrics_server() -> None:
    """Start a Prometheus HTTP server on :9090. Uses multiprocess collector
    for prefork workers, default registry for thread workers."""

    def serve() -> None:
        try:
            HTTPServer(("0.0.0.0", 9090), MetricsHandler).serve_forever()  # noqa: S104
        except Exception as e:
            logger.warning(f"metrics server failed: {e}")

    threading.Thread(target=serve, daemon=True).start()
    mp_dir = os.environ.get("PROMETHEUS_MULTIPROC_DIR")
    logger.info(f"Prometheus metrics server started on :9090 (multiproc={bool(mp_dir)})")
