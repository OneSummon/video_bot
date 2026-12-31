"""Job lifecycle states and permitted transitions."""

from enum import StrEnum


class JobStatus(StrEnum):
    PENDING = "PENDING"
    SEARCHING = "SEARCHING"
    FETCHING_METADATA = "FETCHING_METADATA"
    DOWNLOADING = "DOWNLOADING"
    VALIDATING = "VALIDATING"
    REMUXING = "REMUXING"
    UPLOADING = "UPLOADING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    DELIVERY_UNKNOWN = "DELIVERY_UNKNOWN"


_NEXT: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.PENDING: frozenset({JobStatus.SEARCHING, JobStatus.CANCELLED}),
    JobStatus.SEARCHING: frozenset(
        {JobStatus.FETCHING_METADATA, JobStatus.FAILED, JobStatus.CANCELLED}
    ),
    JobStatus.FETCHING_METADATA: frozenset(
        {
            JobStatus.DOWNLOADING,
            JobStatus.SEARCHING,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        }
    ),
    JobStatus.DOWNLOADING: frozenset(
        {
            JobStatus.VALIDATING,
            JobStatus.SEARCHING,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        }
    ),
    JobStatus.VALIDATING: frozenset(
        {
            JobStatus.REMUXING,
            JobStatus.UPLOADING,
            JobStatus.SEARCHING,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        }
    ),
    JobStatus.REMUXING: frozenset(
        {
            JobStatus.UPLOADING,
            JobStatus.SEARCHING,
            JobStatus.FAILED,
            JobStatus.CANCELLED,
        }
    ),
    JobStatus.UPLOADING: frozenset(
        {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.DELIVERY_UNKNOWN}
    ),
    JobStatus.DELIVERY_UNKNOWN: frozenset({JobStatus.COMPLETED}),
    JobStatus.COMPLETED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
}


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    """Return whether a transition is legal."""
    return target in _NEXT[current]
