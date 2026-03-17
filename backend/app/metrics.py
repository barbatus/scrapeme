"""Prometheus metrics definitions and recording helpers."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

scrape_duration_seconds = Histogram(
    "scrape_duration_seconds",
    "Duration of scrape operations in seconds",
    labelnames=["url_domain", "status"],
    buckets=[0.5, 1, 2.5, 5, 10, 30, 60, 120, 300],
)

scrape_errors_total = Counter(
    "scrape_errors_total",
    "Total number of scrape errors",
    labelnames=["url_domain", "error_type"],
)

llm_request_duration_seconds = Histogram(
    "llm_request_duration_seconds",
    "Duration of LLM API requests in seconds",
    labelnames=["model", "status"],
    buckets=[0.5, 1, 2.5, 5, 10, 30, 60, 120, 300, 600, 1800],
)

llm_request_errors_total = Counter(
    "llm_request_errors_total",
    "Total number of LLM API errors",
    labelnames=["model", "error_type"],
)

graph_execution_duration_seconds = Histogram(
    "graph_execution_duration_seconds",
    "Duration of graph executions in seconds",
    labelnames=["graph_type", "status"],
    buckets=[1, 5, 10, 30, 60, 120, 300, 600, 1800, 3600],
)


def observe_scrape(domain: str, duration: float, *, success: bool) -> None:
    status = "success" if success else "error"
    scrape_duration_seconds.labels(url_domain=domain, status=status).observe(duration)
    if not success:
        scrape_errors_total.labels(url_domain=domain, error_type="scrape_failed").inc()


def observe_llm_request(model: str, duration: float, *, success: bool) -> None:
    status = "success" if success else "error"
    llm_request_duration_seconds.labels(model=model, status=status).observe(duration)
    if not success:
        llm_request_errors_total.labels(model=model, error_type="request_failed").inc()


def observe_graph_execution(graph_type: str, duration: float, *, success: bool) -> None:
    status = "completed" if success else "failed"
    graph_execution_duration_seconds.labels(graph_type=graph_type, status=status).observe(duration)
