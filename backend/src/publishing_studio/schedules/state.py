"""Explicit schedule state machine. Every state change goes through ``transition`` so illegal moves fail
loudly (and are unit-tested exhaustively)."""

from __future__ import annotations

from dataclasses import dataclass

DRAFT = "draft"
SCHEDULED = "scheduled"
UPLOADING = "uploading"
PROCESSING = "processing"
READY_REMOTE = "ready_remote"
ARMED = "armed"
COMPLETED = "completed"
RETRY_WAIT = "retry_wait"
NEEDS_RECONNECT = "needs_reconnect"
NEEDS_REVIEW = "needs_review"
CANCEL_REQUESTED = "cancel_requested"
CANCELLED = "cancelled"
FAILED = "failed"

STATES = (DRAFT, SCHEDULED, UPLOADING, PROCESSING, READY_REMOTE, ARMED, COMPLETED, RETRY_WAIT,
          NEEDS_RECONNECT, NEEDS_REVIEW, CANCEL_REQUESTED, CANCELLED, FAILED)
TERMINAL = {COMPLETED, CANCELLED}

# Job stages of the single publish job that belongs to each schedule.
STAGES = ("upload", "processing", "finalize", "release", "watch", "disarm", "update_remote", "verify_cancel",
          "done")

ALLOWED: dict[str, set[str]] = {
    DRAFT: {SCHEDULED, CANCELLED},
    SCHEDULED: {UPLOADING, CANCELLED, CANCEL_REQUESTED, NEEDS_RECONNECT, NEEDS_REVIEW, FAILED, SCHEDULED},
    UPLOADING: {PROCESSING, RETRY_WAIT, NEEDS_REVIEW, NEEDS_RECONNECT, FAILED, CANCEL_REQUESTED, CANCELLED},
    PROCESSING: {READY_REMOTE, RETRY_WAIT, FAILED, NEEDS_REVIEW, NEEDS_RECONNECT, CANCEL_REQUESTED, CANCELLED},
    READY_REMOTE: {ARMED, COMPLETED, RETRY_WAIT, NEEDS_REVIEW, NEEDS_RECONNECT, CANCEL_REQUESTED, CANCELLED},
    ARMED: {COMPLETED, NEEDS_REVIEW, RETRY_WAIT, CANCEL_REQUESTED, NEEDS_RECONNECT, ARMED},
    RETRY_WAIT: {UPLOADING, PROCESSING, READY_REMOTE, ARMED, FAILED, CANCELLED, CANCEL_REQUESTED,
                 NEEDS_RECONNECT, NEEDS_REVIEW, COMPLETED},
    NEEDS_RECONNECT: {SCHEDULED, RETRY_WAIT, NEEDS_REVIEW, CANCELLED, CANCEL_REQUESTED},
    NEEDS_REVIEW: {SCHEDULED, RETRY_WAIT, CANCELLED, CANCEL_REQUESTED, COMPLETED, FAILED},
    CANCEL_REQUESTED: {CANCELLED, NEEDS_REVIEW, RETRY_WAIT, NEEDS_RECONNECT, COMPLETED},
    FAILED: {SCHEDULED, RETRY_WAIT, CANCELLED},
    COMPLETED: set(),
    CANCELLED: set(),
}


class IllegalTransition(RuntimeError):
    pass


def can_transition(src: str, dst: str) -> bool:
    return dst in ALLOWED.get(src, set())


def transition(schedule, dst: str) -> None:
    src = schedule.state
    if not can_transition(src, dst):
        raise IllegalTransition(f"{src} -> {dst} is not allowed")
    schedule.state = dst


@dataclass(frozen=True)
class Display:
    label: str
    tone: str  # neutral | info | progress | ok | warn | critical
    group: str  # scheduled | pending | success | failed | cancelled | draft


def display(schedule) -> Display:
    """Honest user-facing status. 'Published' only when readback confirmed public visibility."""
    s = schedule.state
    if s == COMPLETED:
        observed = schedule.observed_privacy or schedule.target_visibility
        if observed == "public":
            return Display("Published", "ok", "success")
        if observed == "unlisted":
            return Display("Uploaded — unlisted", "ok", "success")
        return Display("Uploaded privately", "ok", "success")
    table = {
        DRAFT: Display("Draft — not approved", "neutral", "draft"),
        SCHEDULED: Display("Scheduled", "info", "scheduled"),
        UPLOADING: Display("Uploading", "progress", "pending"),
        PROCESSING: Display("Processing on YouTube", "progress", "pending"),
        READY_REMOTE: Display("Finalising", "progress", "pending"),
        ARMED: Display("Release scheduled on YouTube", "info", "pending"),
        RETRY_WAIT: Display("Retrying soon", "warn", "pending"),
        NEEDS_RECONNECT: Display("Needs reconnect", "warn", "pending"),
        NEEDS_REVIEW: Display("Needs your review", "warn", "pending"),
        CANCEL_REQUESTED: Display("Cancellation pending", "warn", "pending"),
        CANCELLED: Display("Cancelled", "neutral", "cancelled"),
        FAILED: Display("Failed", "critical", "failed"),
    }
    return table[s]


REVIEW_REASONS = {
    "ambiguous_upload": "The upload's final response was lost and the session expired. It may or may not exist "
                        "on YouTube. Check YouTube Studio, then link the video ID or approve a new upload.",
    "thumbnail_failed": "The custom thumbnail was refused. Accept YouTube's default thumbnail or replace it "
                        "before the video is released.",
    "missed_window": "The worker could not start before the late-publishing grace period ended, so the public "
                     "release was held instead of publishing late. Reschedule or publish now.",
    "missed_publish_time": "Upload and processing finished after the requested release time, so no past "
                           "publish time was set. Reschedule or publish now.",
    "remote_divergence": "YouTube reports a different visibility than expected. Review the actual state.",
    "remote_missing": "The video can no longer be found on the connected channel.",
    "processing_timeout": "YouTube processing is taking unusually long. Reconcile later.",
    "cancel_unverified": "Cancellation could not be verified on YouTube. Check YouTube Studio.",
    "already_public": "The video was already public, so it could not be cancelled remotely.",
    "update_unverified": "A change to the remote schedule could not be verified.",
    "real_uploads_disabled": "Real YouTube uploads are disabled on this server (P4_ALLOW_REAL_UPLOADS=false). "
                             "Nothing was sent. Ask the operator to enable them, then retry.",
}
