from app.browser.browser_session_task import open_browser_session


def test_session_task_is_acknowledged_at_the_start() -> None:
    """Holding the message for a whole session makes RabbitMQ cut the worker off after 30 minutes."""
    assert open_browser_session.acks_late is False
