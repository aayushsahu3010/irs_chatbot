from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

from rackroom_integration.rackroom import GatewayError

deadline = ContextVar("chat_deadline", default=None)


class ChatTimeout(GatewayError):
    def __init__(self):
        super().__init__("Chat deadline exceeded", status=504)


@contextmanager
def chat_budget(seconds):
    token = deadline.set(monotonic() + seconds)
    try:
        yield
    finally:
        deadline.reset(token)


def remaining(limit=None):
    end = deadline.get()
    if end is None:
        return limit
    seconds = end - monotonic()
    if seconds <= 0:
        raise ChatTimeout()
    return seconds if limit is None else min(limit, seconds)
