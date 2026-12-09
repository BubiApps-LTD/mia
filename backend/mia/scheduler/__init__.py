# SPDX-License-Identifier: AGPL-3.0-only

"""In-process asyncio scheduler with its job queue in ``state.sqlite`` (ADR-0004, U-06, V-06).

Priorities (manual > pull > gap fill > gap scan > backfill), per-source dispatch buckets, backfill newest →
oldest at low priority and a daily gap scan that re-queues missing days or records them as permanent gaps.
"""

from mia.scheduler.buckets import BucketPolicy, SourceBucket
from mia.scheduler.gaps import Coverage, ScanResult, scan_all, scan_coverage, scan_stream
from mia.scheduler.model import (
    GapStatus,
    Job,
    JobKind,
    JobStatus,
    Priority,
    StreamPlan,
    chunks_newest_first,
)
from mia.scheduler.queue import GapRecord, JobQueue
from mia.scheduler.runner import DropJob, Handler, Planner, RetryLater, Scheduler, StopJob, backoff

__all__ = [
    "BucketPolicy",
    "Coverage",
    "DropJob",
    "GapRecord",
    "GapStatus",
    "Handler",
    "Job",
    "JobKind",
    "JobQueue",
    "JobStatus",
    "Planner",
    "Priority",
    "RetryLater",
    "ScanResult",
    "Scheduler",
    "SourceBucket",
    "StopJob",
    "StreamPlan",
    "backoff",
    "chunks_newest_first",
    "scan_all",
    "scan_coverage",
    "scan_stream",
]
