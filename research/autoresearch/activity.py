"""Separate, replayable campaign events. Never mix campaign output into the baseline ledger."""
from threading import Lock

from ..activity import log_event

_writing = Lock()


def record(path, stage, name, *, kind="status", text="", **details):
    # The executor and its parallel workers share one append log.
    with _writing:
        log_event(path, kind, name, text, stage=stage, **details)


def model_events(path, stage, **scope):
    def receive(event):
        meter = {k: event[k] for k in ("usage", "estimate", "duration_ms") if k in event}
        record(path, stage, event["kind"], kind=event["kind"], text=event.get("text", ""), **meter, **scope)
        if event["kind"] in ("model_start", "model_retry"):
            from .workflow import checkpoint
            checkpoint(path)
    return receive
