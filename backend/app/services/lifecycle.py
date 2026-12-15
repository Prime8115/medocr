"""Document status state machine.

    queued ──► processing ──► needs_review ──► approved ──► pushed
       ▲            │              │  ▲           │  │         │
       │            └──► failed ◄──┘  └───────────┘  └─────────┘
       └────────────── failed ──► queued (re-process)

Editing an already-approved document returns it to needs_review (data changed,
must be re-reviewed before re-push).

processing ──► queued: the AI was busy, so the scan goes back in the queue and
is read again shortly, rather than failing in front of the pharmacist.

Any state but pushed ──► cancelled: the bill was withdrawn (an API client's
Cancel). It is kept, not deleted, and goes nowhere from there. A bill already
sent to the shop's software is cancelled there, not here.
"""
from typing import Dict, Set

QUEUED = "queued"
PROCESSING = "processing"
NEEDS_REVIEW = "needs_review"
APPROVED = "approved"
PUSHED = "pushed"
FAILED = "failed"
CANCELLED = "cancelled"

ALL_STATUSES = {QUEUED, PROCESSING, NEEDS_REVIEW, APPROVED, PUSHED, FAILED, CANCELLED}

_ALLOWED: Dict[str, Set[str]] = {
    QUEUED: {PROCESSING, FAILED, CANCELLED},
    PROCESSING: {NEEDS_REVIEW, FAILED, QUEUED, CANCELLED},
    NEEDS_REVIEW: {NEEDS_REVIEW, APPROVED, FAILED, CANCELLED},
    APPROVED: {PUSHED, NEEDS_REVIEW, CANCELLED},
    PUSHED: {PUSHED, NEEDS_REVIEW},  # re-push is idempotent; edits reopen review
    FAILED: {QUEUED, CANCELLED},
    CANCELLED: set(),
}


def can_transition(current: str, target: str) -> bool:
    return target in _ALLOWED.get(current, set())


class InvalidTransition(Exception):
    def __init__(self, current: str, target: str):
        super().__init__(f"Cannot transition document from '{current}' to '{target}'.")
        self.current = current
        self.target = target


def ensure_transition(current: str, target: str) -> None:
    if not can_transition(current, target):
        raise InvalidTransition(current, target)
