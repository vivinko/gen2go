"""バッチジョブのcronディスパッチャー。

`batch_jobs`テーブルを見て、cronの実行時刻が来たジョブ、または即時実行を
要求されたジョブ（`run_requested_at`が入っている行）を、`handler_name`列で
選んだローカルのハンドラ（JOB_HANDLERS）で実行し、結果を`batch_job_runs`に記録する。
dispatcher_daemon.pyが一定間隔でdispatch()を呼ぶ。
"""

import datetime
import hashlib
import json
import logging
import os
import time
import uuid
from typing import Any, Dict, Optional, Tuple

import pytz
from croniter import croniter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from chat_log_analytics_worker import handler as chat_log_analytics_handler
from knowledge_reindex_worker import handler as knowledge_reindex_handler
from message_history_cleanup_worker import handler as message_history_cleanup_handler
from config import settings
from database import SessionLocal, Prompt, GroupProfile, Config
from gen2go_platform.kvstore.generation_log_store import GenerationLogStore

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

# Default/constant settings (overridable via env)
DEFAULT_TIMEZONE = os.environ.get("DEFAULT_TIMEZONE", "Asia/Tokyo")
DISPATCH_LOCK_KEY = int(os.environ.get("LOCK_KEY", "1001"))
MAX_JOBS_PER_INVOCATION = int(os.environ.get("MAX_JOBS_PER_INVOCATION", "200"))


def _generation_log_store() -> GenerationLogStore:
    return GenerationLogStore(db_session_factory=SessionLocal)


def _to_lock_key(value: str) -> int:
    """Convert an arbitrary string to a signed 64bit integer for advisory lock."""
    digest = hashlib.sha256(value.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def acquire_dispatch_lock(session) -> bool:
    result = session.execute(text("select pg_try_advisory_lock(:k) as locked"), {"k": DISPATCH_LOCK_KEY})
    locked = result.scalar()
    return bool(locked)


def release_dispatch_lock(session) -> None:
    session.execute(text("select pg_advisory_unlock(:k)"), {"k": DISPATCH_LOCK_KEY})


def fetch_jobs(session, job_name: Optional[str]) -> list[Dict[str, Any]]:
    base_sql = """
        select job_name, handler_name, cron, tz, enabled, payload,
               timeout_sec, max_retry, concurrency_key, last_dispatched_at,
               run_requested_at
        from batch_jobs
    """
    params: Dict[str, Any] = {}
    where_clause = ""
    if job_name:
        where_clause = "where job_name = :job_name"
        params["job_name"] = job_name
    else:
        # 無効なジョブでも、即時実行を要求されていれば対象にする（console-appの
        # チャット分析の手動実行は、enabled=falseの一回限りの行として登録される）。
        where_clause = "where enabled = true or run_requested_at is not null"

    sql = f"{base_sql} {where_clause} order by job_name asc limit :limit"
    params["limit"] = MAX_JOBS_PER_INVOCATION
    rows = session.execute(text(sql), params).mappings().all()
    return [dict(r) for r in rows]


def _parse_date(date_str: str) -> datetime.date:
    return datetime.datetime.strptime(date_str, "%Y-%m-%d").date()


def _to_utc_range_for_dates(
    start_date: datetime.date, end_date: datetime.date, tz_name: str
) -> Tuple[str, str]:
    tz = pytz.timezone(tz_name)
    start_local = tz.localize(datetime.datetime.combine(start_date, datetime.time.min))
    end_local = tz.localize(datetime.datetime.combine(end_date, datetime.time.max))
    start_utc = start_local.astimezone(pytz.UTC)
    end_utc = end_local.astimezone(pytz.UTC)
    return (
        start_utc.isoformat(timespec="microseconds").replace("+00:00", "Z"),
        end_utc.isoformat(timespec="microseconds").replace("+00:00", "Z"),
    )


def _has_generation_logs(
    store: GenerationLogStore,
    prompt_identifier: str,
    start_utc: str,
    end_utc: str,
) -> bool:
    items = store.query_by_prompt(prompt_identifier, start_utc, end_utc, limit=1)
    return bool(items)


def compute_scheduled_slot(job: Dict[str, Any], now_utc: datetime.datetime) -> Tuple[bool, Optional[datetime.datetime], str]:
    # 即時実行の要求はcronより優先する（console-appが`run_requested_at`を入れる）。
    run_requested_at = job.get("run_requested_at")
    if run_requested_at:
        return True, run_requested_at.astimezone(pytz.UTC), ""
    if not job.get("enabled"):
        return False, None, "disabled"

    tz_name = job.get("tz") or DEFAULT_TIMEZONE
    try:
        tz = pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        return False, None, f"Unknown timezone {tz_name}"

    cron_expr = job.get("cron")
    if not cron_expr:
        return False, None, "cron expression missing"

    try:
        itr = croniter(cron_expr, now_utc.astimezone(tz))
        scheduled_local = itr.get_prev(datetime.datetime)
    except Exception as exc:
        return False, None, f"cron parse error: {exc}"

    last_dispatched_at = job.get("last_dispatched_at")
    if last_dispatched_at:
        # Convert last dispatched to local tz for comparison
        last_local = last_dispatched_at.astimezone(tz)
        if last_local >= scheduled_local:
            return False, None, "already dispatched for this slot"

    scheduled_utc = scheduled_local.astimezone(pytz.UTC)
    return True, scheduled_utc, ""


def record_run(
    session,
    *,
    run_id: str,
    job_name: str,
    scheduled_for: datetime.datetime,
    invoked_at: datetime.datetime,
    status: str,
    request_id: Optional[str],
    error_message: Optional[str],
    payload: Optional[Dict[str, Any]],
) -> None:
    session.execute(
        text(
            """
            insert into batch_job_runs
            (run_id, job_name, scheduled_for, invoked_at, status, invoke_request_id, error_message, payload, created_at)
            values (:run_id, :job_name, :scheduled_for, :invoked_at, :status, :invoke_request_id, :error_message, :payload, now())
            """
        ),
        {
            "run_id": run_id,
            "job_name": job_name,
            "scheduled_for": scheduled_for,
            "invoked_at": invoked_at,
            "status": status,
            "invoke_request_id": request_id,
            "error_message": error_message,
            "payload": json.dumps(payload) if payload is not None else None,
        },
    )


def update_last_dispatched(session, job_name: str, dispatched_at: datetime.datetime) -> None:
    session.execute(
        text("update batch_jobs set last_dispatched_at = :dispatched_at, updated_at = now() where job_name = :job_name"),
        {"dispatched_at": dispatched_at, "job_name": job_name},
    )


def clear_run_request(session, job_name: str) -> None:
    session.execute(
        text("update batch_jobs set run_requested_at = null, updated_at = now() where job_name = :job_name"),
        {"job_name": job_name},
    )


# batch_jobs.handler_name → ハンドラ。各ハンドラは handler(event, context) の形で、
# eventは {"job_name", "run_id", "scheduled_for", "base_payload"[, "force_date"]}。
HANDLER_CHAT_LOG_ANALYTICS = "chat_log_analytics"
HANDLER_MESSAGE_HISTORY_CLEANUP = "message_history_cleanup"
HANDLER_KNOWLEDGE_REINDEX = "knowledge_reindex"

JOB_HANDLERS = {
    HANDLER_CHAT_LOG_ANALYTICS: chat_log_analytics_handler,
    HANDLER_MESSAGE_HISTORY_CLEANUP: message_history_cleanup_handler,
    HANDLER_KNOWLEDGE_REINDEX: knowledge_reindex_handler,
}


def run_handler_with_retry(handler_name: str, event: Dict[str, Any], max_retry: int) -> Tuple[bool, Optional[str]]:
    """handler_nameのハンドラを実行する。失敗したらmax_retry回まで再試行する。

    戻り値は (成功したか, エラーメッセージ)。
    """
    handler = JOB_HANDLERS.get(handler_name or "")
    if handler is None:
        return False, f"unknown handler_name: {handler_name}"
    attempts = max_retry + 1
    for attempt in range(attempts):
        try:
            logger.info("job start: job=%s handler=%s attempt=%s", event.get("job_name"), handler_name, attempt + 1)
            handler(event, None)
            return True, None
        except Exception as exc:
            logger.exception("job failed: job=%s handler=%s", event.get("job_name"), handler_name)
            if attempt < attempts - 1:
                time.sleep(min(2 ** attempt, 8))
            else:
                return False, str(exc)
    return False, "job failed"


def process_job(
    session,
    job: Dict[str, Any],
    now_utc: datetime.datetime,
    *,
    dry_run: bool,
    force_date: Optional[str],
) -> Dict[str, Any]:
    job_name = job["job_name"]
    is_due, scheduled_for, reason = compute_scheduled_slot(job, now_utc)
    if not is_due or scheduled_for is None:
        return {"job_name": job_name, "status": "not_due", "reason": reason}

    run_id = str(uuid.uuid4())
    payload = dict(job.get("payload") or {})
    if job.get("handler_name") == HANDLER_CHAT_LOG_ANALYTICS:
        prompt_identifiers: list[str] = []
        if isinstance(payload.get("prompt_identifier"), str):
            prompt_identifiers = [payload["prompt_identifier"]]
        elif isinstance(payload.get("prompt_identifiers"), list):
            prompt_identifiers = [
                p for p in payload["prompt_identifiers"] if isinstance(p, str)
            ]

        if len(prompt_identifiers) < 1:
            query = (
                session.query(Prompt.identifier)
                .join(Config, Config.group_id == Prompt.group_id)
                .filter(Prompt.use_chat.is_(True))
                .filter(Prompt.use_chat_analytics.is_(True))
                .filter(Config.config_key == "save_generation_log")
                .filter(Config.config_value == "1")
            )
            # 請求プランによる絞り込みはSAAS_FEATURES_ENABLED=1のときだけ行う（core/apiと同じ）。
            # 既定の構成ではcharge_planが'NO_CHARGE_PLAN'のままなので、絞り込むと対象が0件になる。
            if settings.SAAS_FEATURES_ENABLED == "1":
                query = (
                    query.join(GroupProfile, GroupProfile.group_id == Prompt.group_id)
                    .filter(GroupProfile.charge_plan != "NO_CHARGE_PLAN")
                )
            rows = query.distinct().all()
            prompt_identifiers = [str(r[0]) for r in rows if r and r[0]]

        if not prompt_identifiers:
            # チャット分析を有効にしたプロンプトがない（初期状態ではこれが普通）
            record_run(
                session,
                run_id=run_id,
                job_name=job_name,
                scheduled_for=scheduled_for,
                invoked_at=now_utc,
                status="skipped_no_prompts",
                request_id=None,
                error_message=None,
                payload=payload,
            )
            if job.get("run_requested_at"):
                clear_run_request(session, job_name)
            else:
                # 実行枠を消費しないと、次のポーリングから同じ枠でスキップを繰り返す
                update_last_dispatched(session, job_name, scheduled_for)
            return {"job_name": job_name, "status": "skipped_no_prompts"}

        if prompt_identifiers:
            tz_name = payload.get("timezone") or DEFAULT_TIMEZONE
            start_date = _parse_date(payload["start_date"]) if payload.get("start_date") else None
            end_date = _parse_date(payload["end_date"]) if payload.get("end_date") else None
            if start_date is None and end_date is None:
                tz = pytz.timezone(tz_name)
                yesterday = datetime.datetime.now(tz).date() - datetime.timedelta(days=1)
                start_date = yesterday
                end_date = yesterday
                payload = dict(payload)
                payload["start_date"] = start_date.isoformat()
                payload["end_date"] = end_date.isoformat()
            elif start_date is None:
                start_date = end_date
            elif end_date is None:
                end_date = start_date

            start_utc, end_utc = _to_utc_range_for_dates(start_date, end_date, tz_name)
            store = _generation_log_store()
            filtered = [
                pid
                for pid in prompt_identifiers
                if _has_generation_logs(store, pid, start_utc, end_utc)
            ]
            logger.info(
                "chat analytics precheck: job=%s range=%s..%s identifiers=%s matched=%s",
                job_name,
                start_date.isoformat(),
                end_date.isoformat(),
                len(prompt_identifiers),
                len(filtered),
            )
            logger.info(
                "chat analytics identifiers: job=%s identifiers=%s filtered=%s",
                job_name,
                prompt_identifiers,
                filtered,
            )

            if not filtered:
                record_run(
                    session,
                    run_id=run_id,
                    job_name=job_name,
                    scheduled_for=scheduled_for,
                    invoked_at=now_utc,
                    status="skipped_no_logs",
                    request_id=None,
                    error_message="no generation_logs found for prompt_identifiers",
                    payload=payload,
                )
                if job.get("run_requested_at"):
                    clear_run_request(session, job_name)
                else:
                    # 実行枠を消費しないと、次のポーリングから同じ枠でスキップを繰り返す
                    update_last_dispatched(session, job_name, scheduled_for)
                return {"job_name": job_name, "status": "skipped_no_logs"}

            payload = dict(payload)
            payload["prompt_identifiers"] = filtered

    # Job-level concurrency lock
    if job.get("concurrency_key"):
        lock_key = _to_lock_key(job["concurrency_key"])
        locked = session.execute(text("select pg_try_advisory_lock(:k) as locked"), {"k": lock_key}).scalar()
        if not locked:
            record_run(
                session,
                run_id=run_id,
                job_name=job_name,
                scheduled_for=scheduled_for,
                invoked_at=now_utc,
                status="skipped_locked",
                request_id=None,
                error_message="concurrency lock held",
                payload=payload,
            )
            return {"job_name": job_name, "status": "skipped_locked"}

    if dry_run:
        record_run(
            session,
            run_id=run_id,
            job_name=job_name,
            scheduled_for=scheduled_for,
            invoked_at=now_utc,
            status="dry_run",
            request_id=None,
            error_message=None,
            payload=payload,
        )
        return {"job_name": job_name, "status": "dry_run"}

    event = {
        "job_name": job_name,
        "run_id": run_id,
        "scheduled_for": scheduled_for.isoformat(),
        "base_payload": payload,
    }
    if force_date is not None:
        event["force_date"] = force_date

    # 即時実行の要求は、成功・失敗にかかわらず1回で消費する（失敗時に毎回再実行しない）。
    if job.get("run_requested_at"):
        clear_run_request(session, job_name)

    success, error_message = run_handler_with_retry(job.get("handler_name"), event, job.get("max_retry") or 0)
    # batch_job_runs.statusの値: 'invoked'=実行済み / 'invoke_failed'=実行失敗
    status = "invoked" if success else "invoke_failed"
    request_id = None

    record_run(
        session,
        run_id=run_id,
        job_name=job_name,
        scheduled_for=scheduled_for,
        invoked_at=now_utc,
        status=status,
        request_id=request_id,
        error_message=error_message,
        payload=payload,
    )

    # cronの実行枠を消費したことを記録する（即時実行ではcronの枠を消費しない）。
    if success and not job.get("run_requested_at"):
        update_last_dispatched(session, job_name, scheduled_for)

    return {"job_name": job_name, "status": status, "request_id": request_id, "error": error_message}


def dispatch(event: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """期限が来たジョブを実行する（dispatcher_daemon.pyが一定間隔で呼ぶ）。

    eventには dry_run / job_name（1件だけ対象にする）/ force_date を指定できる。
    """
    event = event or {}
    now_utc = datetime.datetime.now(pytz.UTC)
    dry_run = bool(event.get("dry_run", False))
    job_name = event.get("job_name")
    force_date = event.get("force_date")

    session = SessionLocal()
    skipped_no_logs_count = 0
    try:
        if not acquire_dispatch_lock(session):
            logger.info("dispatcher lock already held, exiting")
            return {"status": "locked"}

        jobs = fetch_jobs(session, job_name)
        results = []
        for job in jobs:
            try:
                result = process_job(session, job, now_utc, dry_run=dry_run, force_date=force_date)
                results.append(result)
                if result.get("status") == "skipped_no_logs":
                    skipped_no_logs_count += 1
                session.commit()
            except Exception as exc:
                session.rollback()
                logger.exception("job processing failed for %s", job.get("job_name"))
                results.append({"job_name": job.get("job_name"), "status": "error", "error": str(exc)})

        logger.info("dispatcher summary: skipped_no_logs=%s total_jobs=%s", skipped_no_logs_count, len(results))
        return {"status": "ok", "results": results}
    except SQLAlchemyError as exc:
        session.rollback()
        logger.exception("dispatcher database error")
        raise
    finally:
        try:
            release_dispatch_lock(session)
            session.commit()
        except Exception:
            session.rollback()
        session.close()
