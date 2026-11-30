"""Schedule runner: missed-run policy, duplicate collapse, breaker parking, and incremental runs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from services.agent.context import StateStore
from services.data.earthaccess_client import CircuitBreaker
from services.scheduler.models import Cadence, RunRecord, ScheduleState, TriggerEvent


def compute_next_run(cadence: Cadence, from_dt: datetime, tz: str) -> datetime:
    """Compute timezone-aware next scheduled execution timestamp."""
    zone = ZoneInfo(tz)
    local = from_dt.astimezone(zone)
    if cadence == Cadence.DAILY:
        nxt = local + timedelta(days=1)
    elif cadence == Cadence.WEEKLY:
        nxt = local + timedelta(days=7)
    elif cadence == Cadence.MONTHLY:
        nxt = local + timedelta(days=30)
    elif cadence == Cadence.QUARTERLY:
        nxt = local + timedelta(days=90)
    else:
        nxt = local + timedelta(days=1)
    return nxt.astimezone(UTC)


class ScheduleRunner:
    """Executes external triggers against persisted schedule state with missed-run & dedup rules."""

    def __init__(
        self,
        store: StateStore,
        breaker: CircuitBreaker | None = None,
        missed_grace_minutes: int = 30,
    ) -> None:
        self.store = store
        self.breaker = breaker or CircuitBreaker()
        self.missed_grace_minutes = missed_grace_minutes

    def execute(
        self,
        event: TriggerEvent,
        *,
        observed_granule_ids: list[str] | None = None,
        allow_catchup: bool = False,
    ) -> RunRecord:
        """Handle one verified TriggerEvent idempotently."""
        sched = self.store.get_schedule_by_id(event.schedule_id)
        if not sched:
            raise KeyError(event.schedule_id)

        user_id = sched["user_id"]
        state = sched["state"]

        # Duplicate check inside 24h window via composite run_key
        dedup_key = f"{event.schedule_id}:{event.run_key}"
        if state in (ScheduleState.PAUSED.value, ScheduleState.CANCELED.value):
            run, deduped = self.store.record_schedule_run(
                event.schedule_id,
                user_id,
                dedup_key,
                state="skipped",
                history={"reason": f"schedule_{state}", "fired_at": event.fired_at.isoformat()},
            )
            return RunRecord(
                run_id=run["run_id"],
                schedule_id=event.schedule_id,
                user_id=user_id,
                run_key=event.run_key,
                state="skipped",
                deduped=deduped,
                notice=f"Schedule is {state}; run skipped.",
            )

        # Open circuit breaker -> park schedule, skip retries
        if self.breaker.is_open() or state == ScheduleState.PARKED.value:
            if state != ScheduleState.PARKED.value:
                self.store.update_schedule(
                    user_id,
                    event.schedule_id,
                    sched["version"],
                    state=ScheduleState.PARKED.value,
                )
            run, deduped = self.store.record_schedule_run(
                event.schedule_id,
                user_id,
                dedup_key,
                state="parked",
                history={"reason": "circuit_breaker_open", "fired_at": event.fired_at.isoformat()},
            )
            return RunRecord(
                run_id=run["run_id"],
                schedule_id=event.schedule_id,
                user_id=user_id,
                run_key=event.run_key,
                state="parked",
                deduped=deduped,
                notice="Schedule parked under open circuit breaker; automatic retries skipped.",
            )

        # Missed-window detection (never silent bulk catch-up)
        next_run_iso = sched.get("next_run_at")
        if next_run_iso and not allow_catchup:
            scheduled_dt = datetime.fromisoformat(next_run_iso)
            if event.fired_at - scheduled_dt > timedelta(minutes=self.missed_grace_minutes):
                notice = (
                    f"Missed scheduled window ({scheduled_dt.isoformat()}); skipped per policy. "
                    "Use manual catch-up if this run is still needed."
                )
                run, deduped = self.store.record_schedule_run(
                    event.schedule_id,
                    user_id,
                    dedup_key,
                    state="missed_skipped",
                    history={
                        "scheduled_at": scheduled_dt.isoformat(),
                        "fired_at": event.fired_at.isoformat(),
                        "notice": notice,
                    },
                )
                cadence = Cadence(sched["definition"].get("cadence", "daily"))
                new_next = compute_next_run(cadence, event.fired_at, sched["tz"])
                if not deduped:
                    self.store.update_schedule(
                        user_id,
                        event.schedule_id,
                        sched["version"],
                        next_run_at=new_next.isoformat(),
                    )
                return RunRecord(
                    run_id=run["run_id"],
                    schedule_id=event.schedule_id,
                    user_id=user_id,
                    run_key=event.run_key,
                    state="missed_skipped",
                    deduped=deduped,
                    missed_window=True,
                    notice=notice,
                )

        # Incremental new-granule detection
        previous_runs = self.store.list_runs(user_id, event.schedule_id)
        seen_granules: set[str] = set()
        for prev in previous_runs:
            seen_granules.update(prev.get("history", {}).get("granule_ids", []))
        incoming = observed_granule_ids or []
        new_granules = [g for g in incoming if g not in seen_granules]

        run_state = "succeeded"
        notice_msg = (
            f"Processed {len(new_granules)} new granule(s)."
            if new_granules
            else "No new granules since previous run; incremental check complete."
        )
        run, deduped = self.store.record_schedule_run(
            event.schedule_id,
            user_id,
            dedup_key,
            state=run_state,
            history={
                "fired_at": event.fired_at.isoformat(),
                "granule_ids": new_granules,
                "notice": notice_msg,
            },
        )
        if not deduped:
            cadence = Cadence(sched["definition"].get("cadence", "daily"))
            new_next = compute_next_run(cadence, event.fired_at, sched["tz"])
            self.store.update_schedule(
                user_id,
                event.schedule_id,
                sched["version"],
                last_run_at=event.fired_at.isoformat(),
                next_run_at=new_next.isoformat(),
            )
        return RunRecord(
            run_id=run["run_id"],
            schedule_id=event.schedule_id,
            user_id=user_id,
            run_key=event.run_key,
            state=run_state,
            deduped=deduped,
            new_granules=new_granules,
            notice=notice_msg,
        )
