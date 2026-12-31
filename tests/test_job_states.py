"""Job state transition rules."""

import pytest

from app.job_states import JobStatus, can_transition


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (JobStatus.PENDING, JobStatus.SEARCHING),
        (JobStatus.SEARCHING, JobStatus.FETCHING_METADATA),
        (JobStatus.FETCHING_METADATA, JobStatus.DOWNLOADING),
        (JobStatus.DOWNLOADING, JobStatus.VALIDATING),
        (JobStatus.VALIDATING, JobStatus.REMUXING),
        (JobStatus.VALIDATING, JobStatus.UPLOADING),
        (JobStatus.REMUXING, JobStatus.UPLOADING),
        (JobStatus.UPLOADING, JobStatus.COMPLETED),
        (JobStatus.UPLOADING, JobStatus.DELIVERY_UNKNOWN),
        (JobStatus.DELIVERY_UNKNOWN, JobStatus.COMPLETED),
        (JobStatus.DOWNLOADING, JobStatus.SEARCHING),
        (JobStatus.DOWNLOADING, JobStatus.CANCELLED),
    ],
)
def test_allowed_transition(source: JobStatus, target: JobStatus) -> None:
    assert can_transition(source, target)


@pytest.mark.parametrize(
    ("source", "target"),
    [
        (JobStatus.UPLOADING, JobStatus.CANCELLED),
        (JobStatus.DELIVERY_UNKNOWN, JobStatus.UPLOADING),
        (JobStatus.DELIVERY_UNKNOWN, JobStatus.FAILED),
        (JobStatus.COMPLETED, JobStatus.SEARCHING),
        (JobStatus.PENDING, JobStatus.COMPLETED),
    ],
)
def test_forbidden_transition(source: JobStatus, target: JobStatus) -> None:
    assert not can_transition(source, target)
