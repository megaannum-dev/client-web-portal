"""BE-7 -- asyncio background scheduler that reopens a client's onboarding row
for renewal when a periodic-review document nears expires_at. The loop is
app.core.scheduler.IntervalTask: pure asyncio, no apscheduler dependency.
A tick runs the sweep; unexpected errors are logged and the loop continues.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections import defaultdict

from app.core.scheduler import IntervalTask

logger = logging.getLogger(__name__)

TICK_SECONDS = 86_400  # once a day
_RENEWAL_LOOKAHEAD_DAYS = max(0, int(os.getenv("ONBOARDING_RENEWAL_LOOKAHEAD_DAYS", "30")))


async def _renewal_check_job() -> None:
    """Test seam: run this job's interval loop until cancelled."""
    await make_task()._run()


async def _trigger_due_renewals() -> None:
    from app.core.database import SessionLocal
    from app.libs.onboarding.repository import OnboardingRepository
    from app.libs.onboarding.service import OnboardingService

    db = SessionLocal()
    try:
        repo = OnboardingRepository(db)
        due_docs = repo.due_for_renewal(_RENEWAL_LOOKAHEAD_DAYS)
        by_onboarding = defaultdict(list)
        for doc in due_docs:
            by_onboarding[doc.onboarding_id].append(doc)

        svc = OnboardingService(db)
        for onboarding_id, docs in by_onboarding.items():
            onboarding = repo.get_by_id(onboarding_id)
            if onboarding is None:
                continue
            labels = ", ".join(sorted({d.doc_type for d in docs}))
            svc.reopen_for_renewal(
                onboarding.user_id, due_docs=docs, reason=f"Periodic review due: {labels}"
            )
            logger.info(
                "Onboarding scheduler: reopened user %s for renewal (%s)",
                onboarding.user_id,
                labels,
            )
    finally:
        db.close()


def make_task() -> IntervalTask:
    return IntervalTask(
        task_name="onboarding_renewal_scheduler",
        tick=TICK_SECONDS,
        work=[_trigger_due_renewals],
    )


def start_scheduler() -> asyncio.Task:  # type: ignore[type-arg]
    task = make_task().attach()
    assert task is not None
    logger.info("Onboarding renewal scheduler started (tick every %d s)", TICK_SECONDS)
    return task
