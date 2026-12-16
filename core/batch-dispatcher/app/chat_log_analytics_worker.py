import datetime
import json
import logging
import os
import re
import unicodedata
from collections import Counter, defaultdict
from decimal import Decimal
from typing import Any, Dict, Iterable, List, Optional, Tuple

import pytz
from sqlalchemy import text

from config import settings
from database import SessionLocal, Prompt
from gen2go_platform.kvstore.generation_log_store import GenerationLogStore
from openai import OpenAI

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)

DEFAULT_TIMEZONE = os.environ.get("DEFAULT_TIMEZONE", "Asia/Tokyo")
OPENAI_API_KEY = settings.OPENAI_API_KEY or os.environ.get("OPENAI_API_KEY", "")
CHAT_ANALYTICS_MODEL = settings.CHAT_ANALYTICS_MODEL.strip()
CHAT_ANALYTICS_REASONING_EFFORT = settings.CHAT_ANALYTICS_REASONING_EFFORT.strip()
CHAT_ANALYTICS_TEMPERATURE = settings.CHAT_ANALYTICS_TEMPERATURE.strip()
OPENAI_API_BASE = os.environ.get("OPENAI_API_BASE", "https://api.openai.com/v1")
LLM_TIMEOUT_SEC = int(os.environ.get("LLM_TIMEOUT_SEC", "30"))
MAX_LLM_CALLS_PER_PROMPT = int(os.environ.get("MAX_LLM_CALLS_PER_PROMPT", "200"))

_PUNCT_TRANSLATION = str.maketrans(
    "",
    "",
    r"""!"#$%&'()*+,-./:;<=>?@[\]^_`{|}~"""
    + "、。・「」『』（）()［］[]｛｝{}〈〉《》【】！？：；，．“”‘’",
)

_OPENAI = OpenAI(api_key=OPENAI_API_KEY, base_url=OPENAI_API_BASE)


def _generation_log_store() -> GenerationLogStore:
    return GenerationLogStore(db_session_factory=SessionLocal)


def _parse_payload(event: Dict[str, Any]) -> Dict[str, Any]:
    if not event:
        return {}
    if "base_payload" in event and isinstance(event.get("base_payload"), dict):
        return event["base_payload"]
    return event


def _parse_date(date_str: str) -> datetime.date:
    return datetime.datetime.strptime(date_str, "%Y-%m-%d").date()


def _date_range(start_date: datetime.date, end_date: datetime.date) -> Iterable[datetime.date]:
    current = start_date
    while current <= end_date:
        yield current
        current += datetime.timedelta(days=1)


def _get_latest_date(session, prompt_identifier: str) -> Optional[datetime.date]:
    row = session.execute(
        text(
            """
            select max(date) as latest_date
            from chat_analytics_daily
            where prompt_identifier = :pid
            """
        ),
        {"pid": prompt_identifier},
    ).fetchone()
    if not row:
        return None
    latest = row[0]
    return latest


def _get_group_id(session, prompt_identifier: str) -> Optional[int]:
    row = (
        session.query(Prompt.group_id)
        .filter(Prompt.identifier == prompt_identifier)
        .first()
    )
    if not row:
        return None
    return _to_int(row[0])


def _to_utc_range(date_jst: datetime.date) -> Tuple[str, str]:
    tz = pytz.timezone(DEFAULT_TIMEZONE)
    start_local = tz.localize(datetime.datetime.combine(date_jst, datetime.time.min))
    end_local = start_local + datetime.timedelta(days=1) - datetime.timedelta(microseconds=1)
    start_utc = start_local.astimezone(pytz.UTC)
    end_utc = end_local.astimezone(pytz.UTC)
    return _to_iso(start_utc), _to_iso(end_utc)


def _to_iso(dt: datetime.datetime) -> str:
    return dt.astimezone(pytz.UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _normalize_messages(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [v for v in value if isinstance(v, str) and v.strip()]
    if isinstance(value, str) and value.strip():
        return [value]
    return []


def _to_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, Decimal):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    try:
        return int(str(value))
    except Exception:
        return None


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except Exception:
        return None


def _normalize_term(term: str) -> Optional[str]:
    if not term:
        return None
    normalized = unicodedata.normalize("NFKC", term).strip().lower()
    normalized = normalized.translate(_PUNCT_TRANSLATION)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized or None


def _build_session_text(messages: List[Tuple[datetime.datetime, List[str]]]) -> str:
    if not messages:
        return ""
    messages.sort(key=lambda x: x[0])
    parts: List[str] = []
    for _, msg_list in messages:
        for msg in msg_list:
            msg = msg.strip()
            if msg:
                parts.append(msg)
    return "\n".join(parts)


def _fetch_generation_logs(
    store: GenerationLogStore,
    prompt_identifier: str,
    start_utc: str,
    end_utc: str,
) -> List[Dict[str, Any]]:
    return store.query_by_prompt(prompt_identifier, start_utc, end_utc, scan_forward=True)


def _load_category_hints(
    session,
    prompt_identifier: str,
    date_jst: datetime.date,
    hint_days: int,
) -> List[str]:
    if hint_days <= 0:
        return []
    end_date = date_jst - datetime.timedelta(days=1)
    start_date = end_date - datetime.timedelta(days=hint_days - 1)
    if end_date < start_date:
        return []

    rows = session.execute(
        text(
            """
            select topics
            from chat_analytics_daily
            where prompt_identifier = :pid
              and user_key is null
              and date between :start_date and :end_date
            """
        ),
        {"pid": prompt_identifier, "start_date": start_date, "end_date": end_date},
    ).fetchall()

    counter: Counter[str] = Counter()
    for (topics_value,) in rows:
        if not topics_value:
            continue
        if isinstance(topics_value, str):
            try:
                topics_value = json.loads(topics_value)
            except Exception:
                continue
        if isinstance(topics_value, dict):
            for key, value in topics_value.items():
                normalized = _normalize_term(str(key))
                if normalized:
                    counter[normalized] += _to_int(value) or 0
    return [term for term, _ in counter.most_common(20)]


_LLM_RESPONSE_SCHEMA = {
    "name": "chat_log_analysis",
    "strict": True,
    "schema": {
        "type": "object",
        "properties": {
            "keywords": {"type": "array", "items": {"type": "string"}},
            "topics": {"type": "array", "items": {"type": "string"}},
            "representative_question": {"type": "string"},
        },
        "required": ["keywords", "topics", "representative_question"],
        "additionalProperties": False,
    },
}


def _call_llm(prompt_text: str, category_hints: List[str]) -> Dict[str, Any]:
    if not OPENAI_API_KEY or not CHAT_ANALYTICS_MODEL:
        raise RuntimeError("OPENAI_API_KEY or CHAT_ANALYTICS_MODEL missing")

    system_msg = (
        "You are an analyst. Extract up to 10 keywords and up to 5 topics, "
        "and produce one representative question (<=120 chars). "
        "Return only JSON with keys: keywords (array), topics (array), representative_question (string). "
        "If nothing is found, return empty arrays and empty string."
    )

    user_parts = []
    if category_hints:
        user_parts.append("参考カテゴリ候補: " + ", ".join(category_hints))
    user_parts.append("質問ログ:\n" + prompt_text)
    user_msg = "\n\n".join(user_parts)

    kwargs: Dict[str, Any] = {}
    if CHAT_ANALYTICS_REASONING_EFFORT:
        kwargs["reasoning_effort"] = CHAT_ANALYTICS_REASONING_EFFORT
    if CHAT_ANALYTICS_TEMPERATURE:
        kwargs["temperature"] = float(CHAT_ANALYTICS_TEMPERATURE)

    response = _OPENAI.chat.completions.create(
        model=CHAT_ANALYTICS_MODEL,
        messages=[
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ],
        # 出力の形をスキーマで固定し、呼び出しごとのぶれを抑える
        response_format={"type": "json_schema", "json_schema": _LLM_RESPONSE_SCHEMA},
        timeout=LLM_TIMEOUT_SEC,
        **kwargs,
    )
    result = json.loads(response.choices[0].message.content)
    result["keywords"] = list(result.get("keywords") or [])[:10]
    result["topics"] = list(result.get("topics") or [])[:5]
    return result


def _prepare_llm_input(session_texts: List[str]) -> str:
    if not session_texts:
        return ""
    parts = []
    for idx, text in enumerate(session_texts, start=1):
        if not text:
            continue
        parts.append(f"### session {idx}\n{text}")
    return "\n\n".join(parts)


def _upsert_analytics(
    session,
    *,
    date_jst: datetime.date,
    prompt_identifier: str,
    group_id: Optional[int],
    user_key: Optional[str],
    msg_count: int,
    turn_count: int,
    token_in_sum: Optional[int],
    token_out_sum: Optional[int],
    latency_avg_ms: Optional[int],
    keywords: Optional[Dict[str, int]],
    topics: Optional[Dict[str, int]],
    sample_questions: Optional[List[str]],
) -> None:
    params = {
        "date": date_jst,
        "prompt_identifier": prompt_identifier,
        "group_id": group_id,
        "user_key": user_key,
        "msg_count": msg_count,
        "turn_count": turn_count,
        "token_in_sum": token_in_sum,
        "token_out_sum": token_out_sum,
        "latency_avg_ms": latency_avg_ms,
        "keywords": json.dumps(keywords or {}),
        "topics": json.dumps(topics or {}),
        "sample_questions": json.dumps(sample_questions or []),
    }

    if user_key is None:
        sql = """
            insert into chat_analytics_daily
            (date, prompt_identifier, group_id, user_key, msg_count, turn_count,
             token_in_sum, token_out_sum, latency_avg_ms, keywords, topics, sample_questions, updated_at)
            values (:date, :prompt_identifier, :group_id, :user_key, :msg_count, :turn_count,
                    :token_in_sum, :token_out_sum, :latency_avg_ms, :keywords, :topics, :sample_questions, now())
            on conflict (date, prompt_identifier) where user_key is null
            do update set
              group_id = excluded.group_id,
              msg_count = excluded.msg_count,
              turn_count = excluded.turn_count,
              token_in_sum = excluded.token_in_sum,
              token_out_sum = excluded.token_out_sum,
              latency_avg_ms = excluded.latency_avg_ms,
              keywords = excluded.keywords,
              topics = excluded.topics,
              sample_questions = excluded.sample_questions,
              updated_at = now()
        """
    else:
        sql = """
            insert into chat_analytics_daily
            (date, prompt_identifier, group_id, user_key, msg_count, turn_count,
             token_in_sum, token_out_sum, latency_avg_ms, keywords, topics, sample_questions, updated_at)
            values (:date, :prompt_identifier, :group_id, :user_key, :msg_count, :turn_count,
                    :token_in_sum, :token_out_sum, :latency_avg_ms, :keywords, :topics, :sample_questions, now())
            on conflict (date, prompt_identifier, user_key)
            do update set
              group_id = excluded.group_id,
              msg_count = excluded.msg_count,
              turn_count = excluded.turn_count,
              token_in_sum = excluded.token_in_sum,
              token_out_sum = excluded.token_out_sum,
              latency_avg_ms = excluded.latency_avg_ms,
              keywords = excluded.keywords,
              topics = excluded.topics,
              sample_questions = excluded.sample_questions,
              updated_at = now()
        """

    try:
        session.execute(text(sql), params)
    except Exception as exc:
        logger.warning(
            "Failed to upsert chat_analytics_daily: prompt_identifier=%s, user_key=%s, date=%s, error=%s",
            prompt_identifier,
            user_key,
            date_jst,
            exc,
        )


def _extract_terms(values: List[str]) -> Counter[str]:
    counter: Counter[str] = Counter()
    seen = set()
    for value in values:
        normalized = _normalize_term(value)
        if not normalized or normalized in seen:
            continue
        counter[normalized] += 1
        seen.add(normalized)
    return counter


def handler(event, context):  # noqa: ANN001
    payload = _parse_payload(event or {})
    prompt_identifiers: List[str] = []
    if payload.get("prompt_identifier") is not None:
        pid = str(payload["prompt_identifier"]).strip()
        if pid:
            prompt_identifiers = [pid]
    elif isinstance(payload.get("prompt_identifiers"), list):
        prompt_identifiers = [str(p).strip() for p in payload["prompt_identifiers"] if p]
        prompt_identifiers = [p for p in prompt_identifiers if p]

    if not prompt_identifiers:
        logger.warning("prompt_identifier(s) missing in payload")
        return {"status": "error", "reason": "prompt_identifier(s) missing"}

    category_hint_days = _to_int(payload.get("CATEGORY_HINT_DAYS")) or 1

    tz = pytz.timezone(DEFAULT_TIMEZONE)
    start_date = _parse_date(payload["start_date"]) if payload.get("start_date") else None
    end_date = _parse_date(payload["end_date"]) if payload.get("end_date") else None

    store = _generation_log_store()
    session = SessionLocal()
    results: List[Dict[str, Any]] = []
    group_id_cache: Dict[str, Optional[int]] = {}

    try:
        for prompt_identifier in prompt_identifiers:
            logger.info("chat analytics start: prompt_identifier=%s", prompt_identifier)
            effective_start = start_date
            effective_end = end_date
            if start_date is None and end_date is None:
                latest_date = _get_latest_date(session, prompt_identifier)
                if not latest_date:
                    # No seed yet: scan all generation_logs history up to yesterday
                    effective_start = None
                    effective_end = datetime.datetime.now(tz).date() - datetime.timedelta(days=1)
                else:
                    effective_start = latest_date + datetime.timedelta(days=1)
                    effective_end = datetime.datetime.now(tz).date() - datetime.timedelta(days=1)
                if effective_start is not None and effective_start > effective_end:
                    results.append(
                        {
                            "prompt_identifier": prompt_identifier,
                            "status": "up_to_date",
                            "latest_date": str(latest_date),
                        }
                    )
                    continue
            elif start_date is None:
                effective_start = end_date
            elif end_date is None:
                effective_end = start_date

            llm_calls = 0
            if effective_start is None:
                # Backfill all history: query by prompt_identifier only and group by JST date
                items = _fetch_generation_logs(store, prompt_identifier, "0000-01-01T00:00:00.000000Z", _to_iso(datetime.datetime.now(pytz.UTC)))
                items_by_date: Dict[datetime.date, List[Dict[str, Any]]] = defaultdict(list)
                for item in items:
                    generated_at = item.get("generated_at")
                    try:
                        generated_dt = datetime.datetime.fromisoformat(
                            generated_at.replace("Z", "+00:00")
                        )
                    except Exception:
                        continue
                    local_dt = generated_dt.astimezone(tz)
                    if local_dt.date() <= effective_end:
                        items_by_date[local_dt.date()].append(item)
                date_iter = sorted(items_by_date.keys())
            else:
                date_iter = _date_range(effective_start, effective_end)

            for date_jst in date_iter:
                items = items_by_date[date_jst] if effective_start is None else None
                start_utc, end_utc = _to_utc_range(date_jst)
                if items is None:
                    items = _fetch_generation_logs(store, prompt_identifier, start_utc, end_utc)
                logger.info(
                    "chat analytics fetched: prompt_identifier=%s date=%s items=%s",
                    prompt_identifier,
                    date_jst,
                    len(items),
                )
                if not items:
                    results.append(
                        {
                            "prompt_identifier": prompt_identifier,
                            "date": str(date_jst),
                            "status": "no_items",
                        }
                    )
                    continue

                group_id: Optional[int] = None
                per_user_metrics: Dict[str, Dict[str, Any]] = defaultdict(
                    lambda: {
                        "msg_count": 0,
                        "turn_count": 0,
                        "token_in_sum": 0,
                        "token_out_sum": 0,
                        "token_in_present": False,
                        "token_out_present": False,
                        "latency_sum_ms": 0,
                        "latency_count": 0,
                        "session_messages": defaultdict(list),
                    }
                )
                overall_metrics = {
                    "msg_count": 0,
                    "turn_count": 0,
                    "token_in_sum": 0,
                    "token_out_sum": 0,
                    "token_in_present": False,
                    "token_out_present": False,
                    "latency_sum_ms": 0,
                    "latency_count": 0,
                    "session_messages": defaultdict(list),
                }

                for item in items:
                    try:
                        session_id = item.get("session_id")
                        if not session_id:
                            continue
                        user_key = item.get("user_key")
                        if user_key is None:
                            target_metrics = overall_metrics
                        else:
                            if not isinstance(user_key, str) or not user_key.strip():
                                logger.warning(
                                    "Skipping invalid user_key: prompt_identifier=%s session_id=%s generated_at=%s user_key=%r",
                                    prompt_identifier,
                                    session_id,
                                    item.get("generated_at"),
                                    user_key,
                                )
                                continue
                            target_metrics = per_user_metrics[user_key]
                        if group_id is None:
                            group_id = _to_int(item.get("group_id"))

                        generated_at = item.get("generated_at")
                        try:
                            generated_dt = datetime.datetime.fromisoformat(
                                generated_at.replace("Z", "+00:00")
                            )
                        except Exception:
                            generated_dt = datetime.datetime.now(pytz.UTC)

                        human_msgs = _normalize_messages(item.get("human_message"))
                        ai_msgs = _normalize_messages(item.get("ai_message"))
                        msg_count = len(human_msgs)
                        turn_count = len(human_msgs) + len(ai_msgs)

                        token_in = _to_int(item.get("input_tokens"))
                        token_out = _to_int(item.get("output_tokens"))
                        latency = _to_float(item.get("total_generation_time"))
                        if latency is None:
                            latency = _to_float(item.get("generation_time"))
                        latency_ms = int(latency * 1000) if latency is not None else None

                        target_metrics["msg_count"] += msg_count
                        target_metrics["turn_count"] += turn_count
                        if token_in is not None:
                            target_metrics["token_in_sum"] += token_in
                            target_metrics["token_in_present"] = True
                        if token_out is not None:
                            target_metrics["token_out_sum"] += token_out
                            target_metrics["token_out_present"] = True
                        if latency_ms is not None:
                            target_metrics["latency_sum_ms"] += latency_ms
                            target_metrics["latency_count"] += 1
                        target_metrics["session_messages"][session_id].append(
                            (generated_dt, human_msgs)
                        )
                    except Exception as exc:
                        logger.warning("Skipping invalid item: %s", exc)
                        continue

                category_hints = _load_category_hints(
                    session, prompt_identifier, date_jst, category_hint_days
                )

                if group_id is None:
                    if prompt_identifier not in group_id_cache:
                        group_id_cache[prompt_identifier] = _get_group_id(
                            session, prompt_identifier
                        )
                    group_id = group_id_cache[prompt_identifier]

                if group_id is None:
                    logger.warning(
                        "Missing group_id for prompt_identifier=%s, date=%s; skipping upsert",
                        prompt_identifier,
                        date_jst,
                    )
                    results.append(
                        {
                            "prompt_identifier": prompt_identifier,
                            "date": str(date_jst),
                            "status": "skipped_missing_group_id",
                        }
                    )
                    continue

                per_user_outputs: Dict[str, Dict[str, Any]] = {}
                overall_keywords: Counter[str] = Counter()
                overall_topics: Counter[str] = Counter()
                overall_sample_questions: List[str] = []

                for user_key, metrics in per_user_metrics.items():
                    session_texts = []
                    for session_id, msgs in metrics["session_messages"].items():
                        session_text = _build_session_text(msgs)
                        if session_text:
                            session_texts.append(session_text)

                    prompt_text = _prepare_llm_input(session_texts)
                    if not prompt_text or llm_calls >= MAX_LLM_CALLS_PER_PROMPT:
                        per_user_outputs[user_key] = {
                            "keywords": {},
                            "topics": {},
                            "sample_questions": [],
                        }
                        continue

                    for attempt in range(2):
                        try:
                            llm_calls += 1
                            llm_result = _call_llm(prompt_text, category_hints)
                            keywords = _extract_terms(llm_result.get("keywords", []))
                            topics = _extract_terms(llm_result.get("topics", []))
                            rep_q = llm_result.get("representative_question", "") or ""
                            if isinstance(rep_q, str):
                                rep_q = rep_q.strip()
                            else:
                                rep_q = ""
                            per_user_outputs[user_key] = {
                                "keywords": dict(keywords),
                                "topics": dict(topics),
                                "sample_questions": [rep_q] if rep_q else [],
                            }
                            break
                        except Exception as exc:
                            logger.warning("LLM call failed (attempt %s): %s", attempt + 1, exc)
                            if attempt == 1:
                                per_user_outputs[user_key] = {
                                    "keywords": {},
                                    "topics": {},
                                    "sample_questions": [],
                                }

                if overall_metrics["session_messages"]:
                    overall_session_texts = []
                    for session_id, msgs in overall_metrics["session_messages"].items():
                        session_text = _build_session_text(msgs)
                        if session_text:
                            overall_session_texts.append(session_text)

                    overall_prompt = _prepare_llm_input(overall_session_texts)
                    if overall_prompt and llm_calls < MAX_LLM_CALLS_PER_PROMPT:
                        for attempt in range(2):
                            try:
                                llm_calls += 1
                                llm_result = _call_llm(overall_prompt, category_hints)
                                overall_keywords = _extract_terms(llm_result.get("keywords", []))
                                overall_topics = _extract_terms(llm_result.get("topics", []))
                                rep_q = llm_result.get("representative_question", "") or ""
                                rep_q = rep_q.strip() if isinstance(rep_q, str) else ""
                                overall_sample_questions = [rep_q] if rep_q else []
                                break
                            except Exception as exc:
                                logger.warning("LLM call failed (attempt %s): %s", attempt + 1, exc)

                # per-user upsert
                for user_key, metrics in per_user_metrics.items():
                    output = per_user_outputs.get(user_key, {})
                    latency_avg = (
                        int(metrics["latency_sum_ms"] / metrics["latency_count"])
                        if metrics["latency_count"]
                        else None
                    )
                    _upsert_analytics(
                        session,
                        date_jst=date_jst,
                        prompt_identifier=prompt_identifier,
                        group_id=group_id,
                        user_key=user_key,
                        msg_count=metrics["msg_count"],
                        turn_count=metrics["turn_count"],
                        token_in_sum=metrics["token_in_sum"] if metrics["token_in_present"] else None,
                        token_out_sum=metrics["token_out_sum"] if metrics["token_out_present"] else None,
                        latency_avg_ms=latency_avg,
                        keywords=output.get("keywords"),
                        topics=output.get("topics"),
                        sample_questions=output.get("sample_questions"),
                    )

                # overall upsert
                overall_latency = (
                    int(overall_metrics["latency_sum_ms"] / overall_metrics["latency_count"])
                    if overall_metrics["latency_count"]
                    else None
                )
                _upsert_analytics(
                    session,
                    date_jst=date_jst,
                    prompt_identifier=prompt_identifier,
                    group_id=group_id,
                    user_key=None,
                    msg_count=overall_metrics["msg_count"],
                    turn_count=overall_metrics["turn_count"],
                    token_in_sum=overall_metrics["token_in_sum"]
                    if overall_metrics["token_in_present"]
                    else None,
                    token_out_sum=overall_metrics["token_out_sum"]
                    if overall_metrics["token_out_present"]
                    else None,
                    latency_avg_ms=overall_latency,
                    keywords=dict(overall_keywords),
                    topics=dict(overall_topics),
                    sample_questions=overall_sample_questions[:5],
                )

                session.commit()
                results.append(
                    {
                        "prompt_identifier": prompt_identifier,
                        "date": str(date_jst),
                        "status": "ok",
                        "users": len(per_user_metrics),
                        "llm_calls": llm_calls,
                        "items": len(items),
                    }
                )

        return {"status": "ok", "results": results}
    except Exception:
        session.rollback()
        logger.exception("chat-log-analytics worker failed")
        raise
    finally:
        session.close()
