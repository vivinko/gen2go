from datetime import datetime as dt, timedelta
from typing import Optional
from uuid import UUID

import pytz
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from database import Prompt, get_db
from models import ErrorResponse, GenerationLogsResponse
from util.log_util import LogUtil

router = APIRouter()


def _parse_timestamp(timestamp: str) -> dt:
    normalized_timestamp = timestamp.replace('Z', '+00:00')
    try:
        parsed_timestamp = dt.fromisoformat(normalized_timestamp)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Timestamp is invalid ISO8601 format')
    if parsed_timestamp.tzinfo is None:
        jst = pytz.timezone('Asia/Tokyo')
        return jst.localize(parsed_timestamp)
    return parsed_timestamp


@router.get(
    '/{identifier}',
    tags=['Logs'],
    summary='生成ログ取得',
    description='生成ログを取得します。',
    response_model=GenerationLogsResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'プロンプトまたは生成結果が見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
)
def get_generation_logs(
    request: Request,
    identifier: str = Path(description='プロンプト識別子をセットします。'),
    start_timestamp: Optional[str] = Query(default=None, description='取得開始日時（ISO8601形式。例`2026-06-01T00:00:00+09:00`）'),
    end_timestamp: Optional[str] = Query(default=None, description='取得終了日時（ISO8601形式。例`2026-06-23T23:59:59+09:00`）'),
    x_api_key: Optional[str] = Header(default=None, description='プロンプトごとに発行されるAPIキーをセットします。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    """
    生成ログを取得します。
    """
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

    jst = pytz.timezone('Asia/Tokyo')
    resolved_end_timestamp = _parse_timestamp(end_timestamp) if end_timestamp is not None else dt.now(jst)
    resolved_start_timestamp = (
        _parse_timestamp(start_timestamp)
        if start_timestamp is not None
        else resolved_end_timestamp - timedelta(days=30)
    )
    if resolved_start_timestamp > resolved_end_timestamp:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='start_timestamp must be before end_timestamp')

    logs = log_util.get_generation_log_by_timestamp(identifier_uuid, resolved_start_timestamp, resolved_end_timestamp)
    return GenerationLogsResponse(logs=logs)
