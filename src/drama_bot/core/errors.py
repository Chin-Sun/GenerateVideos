"""Core error types and id helper shared by every core module.

Responsible for: the three exception classes core uses as boundary signals and `uid`.
Not responsible for: HTTP status mapping (api.py) or retry policy (worker.py).
Key exports: Forbidden, Conflict, LeaseLost, uid.
Design and failure semantics: Forbidden (identity or ownership), Conflict (stale state,
CAS loss, illegal transition) and LeaseLost (a stale worker must stop) are distinct types so
callers can map them to 403 / 409 / silent stop without parsing messages.
"""
from uuid import uuid4


def uid() -> str:
    """Return a new opaque 32-char hex id; collisions are treated as impossible."""
    return uuid4().hex


class Forbidden(PermissionError):
    """Identity is not allow-listed, or the resource belongs to another owner."""


class Conflict(RuntimeError):
    """State moved on (CAS lost, wrong state). The caller must re-read before retrying."""


class LeaseLost(RuntimeError):
    """A worker lease expired or was taken over; the holder must not write any more."""
