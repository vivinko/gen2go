from fastapi import APIRouter, Header, Path, Request, status, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from uuid import uuid4, UUID
from datetime import datetime as dt, timezone
import json
from typing import Any, Optional
from database import get_db, SessionLocal, Prompt, Tool
from models import (
    GenerateQuery,
    ErrorResponse,
    JobEnqueueResponse,
    JobStatusResponse,
    JobEvent,
    StopRequest,
    StopResponse,
)
from util.log_util import LogUtil
from config import settings
from gen2go_platform.object_storage import get_s3_client
from gen2go_platform.queue.compute import PostgresComputeJobQueue
from util.job_status_store import JobStatusStore, STAGE_DEFINITIONS, STAGE_TOTAL, JobStatusRecord
from util.chat_history_util import get_chat_message_history
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage


def _stringify_message_content(content: Any) -> str:
    if content is None:
        return ''
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get('type') == 'text' and part.get('text'):
                parts.append(str(part['text']))
            else:
                parts.append(_stringify_message_content(part))
        return '\n'.join(p.strip() for p in parts if p and p.strip())
    if isinstance(content, (HumanMessage, AIMessage, SystemMessage)):
        return _stringify_message_content(content.content)
    return str(content).strip()


def _normalize_history_messages(raw_history: Any) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []

    def normalize_item(item: Any) -> Optional[dict[str, str]]:
        role: Optional[str] = None
        content: Optional[str] = None

        if isinstance(item, dict):
            role = item.get('role') or item.get('type')
            content = item.get('content') or item.get('text') or item.get('message')
        elif isinstance(item, list):
            for part in item:
                candidate = normalize_item(part)
                if candidate:
                    return candidate
            return None
        else:
            message_type = getattr(item, 'type', None)
            if message_type in ('human', 'ai', 'system'):
                role = {'human': 'user', 'ai': 'assistant', 'system': 'system'}.get(message_type, message_type)
            if hasattr(item, 'role'):
                role = getattr(item, 'role')
            content = _stringify_message_content(getattr(item, 'content', None))

        if role is None:
            return None
        if content is None:
            content = _stringify_message_content(item)
        content = _stringify_message_content(content)
        if not content:
            return None
        if role not in ('user', 'assistant', 'system'):
            role = 'user' if role in ('human',) else 'assistant' if role == 'ai' else 'system'
        return {'role': role, 'content': content}

    if isinstance(raw_history, list):
        for item in raw_history:
            normalized_item = normalize_item(item)
            if normalized_item:
                normalized.append(normalized_item)
    else:
        normalized_item = normalize_item(raw_history)
        if normalized_item:
            normalized.append(normalized_item)
    return normalized


def _load_and_normalize_history(prompt_identifier: UUID | str, session_id: Optional[str], existing: Any) -> Optional[list[dict[str, str]]]:
    if not session_id:
        return None
    if existing is not None:
        history = _normalize_history_messages(existing)
        return history if history else []
    try:
        history = get_chat_message_history(prompt_identifier, session_id, history_size=20)
        normalized = _normalize_history_messages(history.messages)
        return normalized if normalized else []
    except Exception:
        return []


def _load_prompt_with_auth(
    request: Request,
    identifier: str,
    x_api_key: Optional[str],
    db: Session,
) -> tuple[Prompt, UUID]:
    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')

    prompt = db.query(Prompt).filter(Prompt.identifier == identifier_uuid).first()
    if prompt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Prompt not found')

    origin = request.headers.get('Origin')
    if origin is None:
        if x_api_key is None:
            raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail='API Key required')
        if x_api_key != prompt.api_key:
            raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail='API Key invalid')
    return prompt, identifier_uuid

router = APIRouter()


@router.post(
    '/{identifier}/jobs',
    tags=['Generation'],
    summary='非同期生成ジョブの受付',
    description='長時間の生成を非同期ジョブとして受け付けます。即時にjob_idを返し、完了後は/lookupで取得できます。',
    response_model=JobEnqueueResponse,
    response_model_exclude_none=True,
    responses={
        202: {'description': 'ジョブを受け付けました'},
        400: {'model': ErrorResponse},
        402: {'model': ErrorResponse},
        404: {'model': ErrorResponse},
        500: {'model': ErrorResponse},
    }
)
async def enqueue_job(
    request: Request,
    query: GenerateQuery,
    identifier: str = Path(description='プロンプト識別子'),
    x_api_key: str | None = Header(default=None, description='APIキー'),
    db: Session = Depends(get_db),
):
    prompt, _ = _load_prompt_with_auth(request, identifier, x_api_key, db)
    response_body = await _enqueue_job_core(
        request=request,
        identifier=identifier,
        prompt=prompt,
        query=query,
        db=db,
    )
    return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content=response_body)


@router.get(
    '/{identifier}/jobs/{job_id}',
    tags=['Generation'],
    summary='非同期生成ジョブのステータス取得',
    description='ジョブの軽量ステータスを返します。完了時は/lookupで結果を取得してください。',
    response_model=JobStatusResponse,
    response_model_exclude_none=True,
)
async def job_status(
    request: Request,
    identifier: str = Path(description='プロンプト識別子'),
    job_id: str = Path(description='ジョブID（= lookup_key）'),
    x_api_key: str | None = Header(default=None, description='APIキー'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    logger = log_util.get_logger()

    # Prompt/APIキー検証
    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')
    prompt = db.query(Prompt).filter(Prompt.identifier == identifier_uuid).first()
    if prompt is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'Prompt not found'})
    origin = request.headers.get('Origin')
    if origin is None:
        if x_api_key is None:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key required'})
        if x_api_key != prompt.api_key:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key invalid'})

    status_store = JobStatusStore()
    status_record = status_store.get_status(job_id, identifier)
    generation_log = None
    final_prompt_identifier = _resolve_final_prompt_identifier(db, prompt)

    # まず job_statuses を見る。queued のまま更新されていない通常生成を救済するため、
    # 非終端ステータスでも generation_log が存在すれば completed として返す。
    if status_record:
        if status_record.status not in ('completed', 'failed', 'cancelled'):
            generation_log = log_util.lookup_generation_log(prompt_identifier=final_prompt_identifier, lookup_key=job_id)
            if generation_log:
                return _status_response_from_generation_log(job_id, generation_log)
        return _status_response_from_record(status_record)

    # job_statuses に無い場合は generation_logs だけを見て、完了済みなら completed とみなす
    generation_log = log_util.lookup_generation_log(prompt_identifier=final_prompt_identifier, lookup_key=job_id)
    if generation_log:
        return _status_response_from_generation_log(job_id, generation_log)

    # job_statuses・generation_logsのどちらにもない場合、オブジェクトストレージに
    # ジョブの入力ファイルがあれば queued とみなす
    try:
        s3 = get_s3_client(settings)
        s3.head_object(Bucket=settings.BATCH_JOB_BUCKET_NAME, Key=f'{identifier}/{job_id}_job.json')
        return _build_fallback_status(
            job_id=job_id,
            status_code='queued',
            stage_code='queued',
            progress=0,
            status_message='ジョブをキューに登録しました',
            label_override='キュー待ち',
        )
    except Exception:
        pass

    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Job not found')



@router.get(
    '/{identifier}/jobs/{job_id}/events',
    tags=['Generation'],
    summary='非同期生成ジョブのイベント取得',
    description='ジョブ進行中のイベントログを返します。',
    response_model=list[JobEvent],
    response_model_exclude_none=True,
)
async def job_events(
    request: Request,
    identifier: str = Path(description='プロンプト識別子'),
    job_id: str = Path(description='ジョブID（= lookup_key）'),
    x_api_key: str | None = Header(default=None, description='APIキー'),
    db: Session = Depends(get_db),
):
    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')

    prompt = db.query(Prompt).filter(Prompt.identifier == identifier_uuid).first()
    if prompt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Prompt not found')

    origin = request.headers.get('Origin')
    if origin is None:
        if x_api_key is None:
            raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail='API Key required')
        if x_api_key != prompt.api_key:
            raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail='API Key invalid')

    status_store = JobStatusStore()
    events = status_store.list_events(job_id, identifier)
    return events


async def _enqueue_job_core(
    *,
    request: Optional[Request],
    identifier: str,
    prompt: Prompt,
    query: GenerateQuery,
    db: Session,
) -> dict[str, Any]:
    job_id = query.lookup_key if query.lookup_key else str(uuid4())
    session_id: Optional[str] = query.session_id
    session_enabled = bool(getattr(query, 'session', False) or session_id or query.message_histories)
    if session_enabled and not session_id:
        session_id = str(uuid4())
        query.session_id = session_id
    if session_enabled:
        query.session = True
        normalized_history = _load_and_normalize_history(prompt.identifier, session_id, query.message_histories)
        if normalized_history is not None:
            query.message_histories = normalized_history
    else:
        query.session = False
        query.session_id = None
        query.message_histories = None
        session_id = None

    submitted_at = dt.now(timezone.utc)
    submitted_at_iso = submitted_at.isoformat()

    s3_key = f'{identifier}/{job_id}_job.json'
    try:
        s3 = get_s3_client(settings)
        body = query.model_dump(mode='json', exclude_none=True)
        # Ensure system_params are persisted for the worker even if alias/casing differs
        if query.system_params is not None:
            body['system_params'] = query.system_params
        body['lookup_key'] = job_id
        body['streaming'] = False
        body['queued_at'] = submitted_at_iso
        s3.put_object(
            Bucket=settings.BATCH_JOB_BUCKET_NAME,
            Key=s3_key,
            Body=json.dumps(body, ensure_ascii=False).encode('utf-8'),
            ContentType='application/json',
        )
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f'S3 put error: {e}')

    # ジョブはPostgresキュー（compute_jobs）に入れ、常駐ワーカー（worker_daemon.py）が処理する。
    try:
        queue = PostgresComputeJobQueue(db_session_factory=SessionLocal)
        queue.enqueue({
            'job_id': job_id,
            'identifier': identifier,
            'job_kind': query.job_kind,
            's3_bucket': settings.BATCH_JOB_BUCKET_NAME,
            's3_key': s3_key,
        })
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f'Compute job enqueue error: {e}')

    status_store = JobStatusStore()
    stage_info = STAGE_DEFINITIONS.get('queued', {'label': 'キュー待ち', 'ordinal': 0})
    try:
        status_store.put_status(
            job_id=job_id,
            identifier=identifier,
            status='queued',
            stage_code='queued',
            stage_label=stage_info.get('label'),
            stage_ordinal=stage_info.get('ordinal'),
            stage_total=STAGE_TOTAL,
            progress=0,
            status_message='ジョブをキューに登録しました',
            result_lookup_key=job_id,
            poll_after_seconds=2,
            updated_at=submitted_at_iso,
        )
        status_store.put_event(
            job_id=job_id,
            identifier=identifier,
            stage='queued',
            message='ジョブをキューに登録しました',
            payload=None,
            timestamp=submitted_at_iso,
        )
    except Exception:
        pass

    if session_id and getattr(query, 'session', False):
        try:
            history = get_chat_message_history(prompt.identifier, session_id, history_size=20)
            history.add_user_message(query.prompt)
        except Exception:
            pass

    status_url = _build_status_url(request, identifier, job_id)
    response_body = {
        'job_id': job_id,
        'status': 'queued',
        'status_url': status_url,
        'result_lookup_key': job_id,
        'poll_after_seconds': 2,
        'submitted_at': submitted_at_iso,
    }
    return response_body


def _build_status_url(request: Optional[Request], identifier: str, job_id: str) -> str:
    if request is not None:
        status_url = str(request.url_for('job_status', identifier=identifier, job_id=job_id))
        if status_url.startswith('http://'):
            return 'https://' + status_url[len('http://'):]
        return status_url
    base_url = (getattr(settings, 'API_ROOT', '') or '').rstrip('/')
    if base_url:
        return f'{base_url}/{identifier}/jobs/{job_id}'
    return f'/{identifier}/jobs/{job_id}'


# ----------------------------
# Job status helpers
# ----------------------------
_STAGE_PROGRESS_MAP = {
    'queued': 0,
    'planning': 10,
    'researching': 40,
    'synthesizing': 75,
    'finalizing': 90,
    'completed': 100,
    'failed': None,
    'cancelled': None,
}


def _stage_progress(stage_code: Optional[str]) -> Optional[int]:
    if not stage_code:
        return None
    return _STAGE_PROGRESS_MAP.get(stage_code)


def _build_stage(code: str, label: Optional[str], ordinal: Optional[int], total: Optional[int]) -> dict[str, Any]:
    return {
        'code': code,
        'label': label if label is not None else STAGE_DEFINITIONS.get(code, {}).get('label'),
        'ordinal': ordinal if ordinal is not None else STAGE_DEFINITIONS.get(code, {}).get('ordinal', 0),
        'total_stages': total if total is not None else STAGE_TOTAL,
    }


def _status_response_from_record(record: JobStatusRecord) -> dict[str, Any]:
    status_value = record.status or 'queued'
    stage_code = record.stage_code or status_value
    stage_label = record.stage_label or STAGE_DEFINITIONS.get(stage_code, {}).get('label')
    stage_ordinal = record.stage_ordinal
    stage_total = record.stage_total if record.stage_total is not None else STAGE_TOTAL
    progress = record.progress if record.progress is not None else _stage_progress(stage_code)
    poll_after_seconds = record.poll_after_seconds
    if poll_after_seconds is None:
        poll_after_seconds = 5 if status_value in ('completed', 'failed', 'cancelled') else 2
    result_available = status_value in ('completed', 'failed', 'cancelled') or bool(record.generated_at or record.result_lookup_key)
    return {
        'job_id': record.job_id,
        'status': status_value,
        'result_available': result_available,
        'generated_at': record.generated_at,
        'stage': _build_stage(stage_code, stage_label, stage_ordinal, stage_total),
        'progress': progress,
        'status_message': record.status_message,
        'updated_at': record.updated_at,
        'result_lookup_key': record.result_lookup_key,
        'estimated_completion_at': record.estimated_completion_at,
        'poll_after_seconds': poll_after_seconds,
        'error': record.error,
    }


def _status_response_from_generation_log(job_id: str, item: dict[str, Any]) -> dict[str, Any]:
    stage_code = 'completed'
    stage_def = STAGE_DEFINITIONS.get(stage_code, {})
    generated_at = item.get('generated_at') or item.get('start_time')
    return {
        'job_id': job_id,
        'status': 'completed',
        'result_available': True,
        'generated_at': generated_at,
        'stage': _build_stage(stage_code, stage_def.get('label'), stage_def.get('ordinal'), STAGE_TOTAL),
        'progress': 100,
        'status_message': '生成が完了しました',
        'updated_at': generated_at,
        'result_lookup_key': job_id,
        'estimated_completion_at': None,
        'poll_after_seconds': 5,
        'error': None,
    }


def _resolve_final_prompt_identifier(db: Session, prompt: Prompt) -> UUID:
    """forward_prompt があれば転送先の Prompt.identifier を返す。失敗時は元の identifier を返す。"""
    try:
        forward_prompt_tool: Tool | None = db.query(Tool).filter(
            Tool.prompt_id == prompt.id,
            Tool.enabled == True,
            Tool.tool_type == 'forward_prompt',
        ).first()
        if forward_prompt_tool:
            forward_prompt = db.query(Prompt).filter(Prompt.id == forward_prompt_tool.invoke_prompt_id).first()
            if forward_prompt:
                return forward_prompt.identifier
    except Exception:
        pass
    return prompt.identifier


def _build_fallback_status(
    *,
    job_id: str,
    status_code: str,
    stage_code: str,
    progress: Optional[int],
    status_message: str,
    label_override: Optional[str] = None,
    updated_at: Optional[str] = None,
) -> dict[str, Any]:
    now_iso = updated_at or dt.now(timezone.utc).isoformat()
    stage_def = STAGE_DEFINITIONS.get(stage_code, {'label': stage_code, 'ordinal': STAGE_TOTAL})
    return {
        'job_id': job_id,
        'status': status_code,
        'result_available': status_code == 'completed',
        'generated_at': None,
        'stage': {
            'code': stage_code,
            'label': label_override or stage_def.get('label', stage_code),
            'ordinal': stage_def.get('ordinal', STAGE_TOTAL),
            'total_stages': STAGE_TOTAL,
        },
        'progress': progress,
        'status_message': status_message,
        'updated_at': now_iso,
        'result_lookup_key': job_id,
        'estimated_completion_at': None,
        'poll_after_seconds': 3 if status_code not in ('completed', 'failed', 'cancelled') else 5,
        'error': None,
    }


@router.post(
    '/{identifier}/stop',
    tags=['Generation'],
    summary='実行中のジョブを停止',
    description='非同期ジョブをクライアントから停止します。',
    response_model=StopResponse,
    responses={
        400: {'model': ErrorResponse},
        402: {'model': ErrorResponse},
        404: {'model': ErrorResponse},
    },
)
async def stop_execution(
    request: Request,
    body: StopRequest,
    identifier: str = Path(description='プロンプト識別子'),
    x_api_key: str | None = Header(default=None, description='APIキー'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    prompt, identifier_uuid = _load_prompt_with_auth(request, identifier, x_api_key, db)
    logger = log_util.get_logger()

    reason = body.reason or ''
    status_store = JobStatusStore()
    record = status_store.get_status(body.job_id, identifier=str(identifier_uuid))
    if record is None:
        return {'status': 'not_found', 'message': '対象のジョブが見つかりません', 'cancelled': False}
    if record.status in ('completed', 'failed', 'cancelled'):
        return {'status': 'completed', 'message': '既に完了または停止済みです', 'cancelled': False}

    status_store.put_status(
        job_id=body.job_id,
        identifier=str(identifier_uuid),
        status='cancelled',
        stage_code='cancelled',
        stage_label=STAGE_DEFINITIONS['cancelled']['label'],
        stage_ordinal=STAGE_DEFINITIONS['cancelled']['ordinal'],
        stage_total=STAGE_TOTAL,
        progress=100,
        status_message='クライアントからのリクエストで停止しました',
        result_lookup_key=record.result_lookup_key or body.job_id,
        error={
            'user_message': 'ジョブをキャンセルしました。',
            'developer_message': reason or None,
            'code': 'cancelled',
        },
    )
    status_store.put_event(
        job_id=body.job_id,
        identifier=str(identifier_uuid),
        stage='cancelled',
        message='停止要求を受け付けました' + (f' ({reason})' if reason else ''),
    )
    logger.info('stop requested for job_id=%s identifier=%s reason=%s', body.job_id, identifier, reason)
    return {'status': 'accepted', 'message': 'ジョブの停止を受け付けました', 'cancelled': True}
