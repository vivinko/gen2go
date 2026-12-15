from fastapi import APIRouter, Header, Path, Request, status, Depends, HTTPException
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session
from typing import Optional
from uuid import UUID
import uuid
import requests
from datetime import datetime as dt, timezone
from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from database import get_db, Prompt, GroupProfile, Config, AIModel
from config import settings
from decimal import Decimal
from models import *
from util.log_util import LogUtil
from util.data_util import *
from util.system_message_util import render_system_message
from util.chat_history_util import get_chat_message_history
from services.image_generation import ImageGenerationService

router = APIRouter()

@router.post(
    '/{identifier}/generate_image',
    tags=['Generation'],
    summary='画像生成',
    description='画像を生成します。',
    response_model=GenerateImageResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'プロンプトが見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
    response_model_exclude_none=True,
)
async def generate_image(
    request: Request,
    query: GenerateImageQuery,
    identifier: str = Path(description='プロンプト識別子をセットします。'),
    x_api_key: Optional[str] = Header(default=None, description='プロンプトごとに発行されるAPIキーをセットします。フロントエンドから呼び出す場合は、プロンプトの許可オリジンにセットされたオリジンからのアクセスであればAPIキーのセットは不要です。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    logger = log_util.get_logger(query.debug)
    logger.info(('generate_image', request.path_params, query.debug))
    logger.debug({
        'event': 'image_generate_request',
        'identifier': identifier,
        'prompt_length': len(query.prompt or ''),
        'size': query.size,
        'aspect_ratio': query.aspect_ratio,
        'session': query.session,
        'session_id': query.session_id,
        'user_key': query.user_key,
    })

    total_start_time = dt.now(timezone.utc)

    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')

    prompt = (
        db.query(Prompt)
        .filter(Prompt.identifier == identifier_uuid)
        .first()
    )
    if prompt is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'Prompt not found'})

    origin = request.headers.get('Origin')
    if origin is None:
        if x_api_key is None:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key required'})
        if x_api_key != prompt.api_key:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key invalid'})

    image_model = _resolve_image_model(prompt, db)
    if image_model is None:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={'detail': 'Image model not configured'})

    consumption_credits = getattr(image_model, 'consumption_credits', None)
    if consumption_credits is None:
        consumption_credits = getattr(prompt.ai_models, 'consumption_credits', None)

    # 課金状況の確認（SAAS_FEATURES_ENABLED=0（既定）ではスキップする）
    group_profile: GroupProfile = db.query(GroupProfile).filter(GroupProfile.auth_group == prompt.auth_group).first()
    if settings.SAAS_FEATURES_ENABLED == '1' and (group_profile is None or group_profile.charge_plan == 'NO_CHARGE_PLAN'):
        if consumption_credits == 1.0:
            url = '%s/usage.json' % settings.MANAGEMENT_API_ROOT
            res = requests.post(url, headers={
                'Content-Type': 'application/json',
                'x-api-key': settings.MANAGEMENT_API_KEY
            }, json={
                'group_id': prompt.auth_group.id
            })
            if res.status_code != 200:
                return JSONResponse(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, content={'detail': 'Get cunsumption units error'})
            response = res.json()
            group_profile.monthly_consumption_credits = response['total_consumption_credits']
            group_profile.monthly_consumption_updated_at = dt.now(timezone.utc)
            db.commit()
            if Decimal(response['total_consumption_credits']) > Decimal(settings.NO_CHARGE_PLAN_AMOUNT):
                return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'Charge plan required (MONTHLY LIMIT OVER)'})
        else:
            return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'Charge plan required (NO CHARGE PLAN)'})

    config = {}
    rows = db.query(Config).filter(Config.auth_group == prompt.auth_group).all()
    for row in rows:
        if row.config_value is not None and row.config_value != '':
            config[row.config_key] = row.config_value

    api_key = None
    model_api_key_mode = 'HOSTED'
    provider = (getattr(image_model, 'ai_model_class', None) or '').upper()
    logger.debug({
        'event': 'image_generate_model',
        'provider': provider,
        'model': getattr(image_model, 'ai_model_name', None),
        'model_api_key_mode': model_api_key_mode,
    })
    if provider == 'OPENAI':
        api_key = config.get('openai_api_key') or settings.OPENAI_API_KEY
        if config.get('openai_api_key'):
            model_api_key_mode = 'SELF_KEY'
    elif provider == 'GOOGLE':
        api_key = config.get('google_api_key') or settings.GOOGLE_API_KEY
        if config.get('google_api_key'):
            model_api_key_mode = 'SELF_KEY'
    else:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={'detail': f'Image model class {provider} not support'})

    system_message = render_system_message(prompt=prompt, query=query, on_error='raise', logger=logger)
    prompt_text = query.prompt
    history = None
    if query.session:
        if query.session_id is None:
            query.session_id = str(uuid.uuid4())
        history = get_chat_message_history(prompt.identifier, query.session_id, history_size=20)
    if history is not None:
        prompt_text = _compose_prompt_with_history(
            system_message=system_message,
            history_messages=history.messages,
            user_prompt=query.prompt,
        )
    elif system_message:
        prompt_text = f'{system_message}\n\n{query.prompt}'

    service = ImageGenerationService(logger=logger)
    result = service.generate(
        provider=provider,
        model=getattr(image_model, 'ai_model_name', None) or '',
        prompt=prompt_text,
        size=query.size,
        aspect_ratio=query.aspect_ratio,
        api_key=api_key,
        user_key=query.user_key,
    )
    logger.debug({
        'event': 'image_generate_result',
        'provider': result.provider,
        'model': result.model,
        'size': result.size,
        'aspect_ratio': result.aspect_ratio,
        'input_tokens': result.input_tokens,
        'output_tokens': result.output_tokens,
        'total_tokens': result.total_tokens,
        'usage': result.usage,
    })

    filename = service.save_image(
        image_bytes=result.image_bytes,
        identifier=identifier,
        content_type=result.mime_type or 'image/png',
    )
    image_key = f'{identifier}/{filename}'
    image_url = _build_image_url(request, identifier, filename)
    logger.debug({
        'event': 'image_generate_storage',
        'image_key': image_key,
        'image_url': image_url,
        'image_bytes': len(result.image_bytes) if result.image_bytes else 0,
        'mime_type': result.mime_type,
    })

    ai_message = f'![image]({image_url})'
    end_time = dt.now(timezone.utc)

    if history is not None:
        if len(history.messages) < 1 and system_message:
            history.add_message(SystemMessage(content=system_message))
        history.add_user_message(query.prompt)
        history.add_ai_message(ai_message)

    try:
        save_content = getattr(prompt, 'save_content', True)
        log_util.save_generation_log(
            prompt=prompt,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            system_message=system_message,
            human_message=query.prompt,
            ai_message=ai_message,
            start_time=total_start_time,
            generation_time=end_time - total_start_time,
            total_generation_time=end_time - total_start_time,
            knowledge_store=None,
            context_docs=None,
            save_content=save_content,
            model_api_key_mode=model_api_key_mode,
            is_custom_model=False,
            lookup_key=None,
            session_id=query.session_id,
            input_image_size=None,
            user_key=query.user_key,
            use_examples=False,
            use_tool=False,
            use_deep_research=False,
            use_image_model=True,
            tool_requests=None,
            tool_responses=None,
            params={'size': query.size, 'aspect_ratio': query.aspect_ratio},
            system_params=query.system_params,
            ai_app=False,
            image_url=image_url,
            image_key=image_key,
        )
    except Exception as e:
        logger.warning('save_generation_log failed: %s', e)

    return GenerateImageResponse(
        ai_message=ai_message,
        image_url=image_url,
        image_key=image_key,
        generated_at=total_start_time.isoformat(),
    )


@router.get(
    '/{identifier}/images/{filename}',
    tags=['Generation'],
    summary='生成画像の取得',
    description='画像生成で作成した画像を返します。URLは画像生成のレスポンス（`image_url`）に含まれます。',
    responses={
        200: {'content': {'image/png': {}, 'image/jpeg': {}, 'image/webp': {}}, 'description': '画像'},
        404: {'model': ErrorResponse, 'description': '画像が見つからない場合'},
    },
)
async def get_image(
    identifier: str = Path(description='プロンプト識別子をセットします。'),
    filename: str = Path(description='画像のファイル名をセットします。'),
):
    try:
        identifier = str(UUID(identifier))
    except ValueError:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Image not found')
    loaded = ImageGenerationService().load_image(identifier=identifier, filename=filename)
    if loaded is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Image not found')
    body, content_type = loaded
    # ファイル名はランダムで、同じURLの中身は変わらないため長くキャッシュさせる
    return Response(
        content=body,
        media_type=content_type,
        headers={
            'Cache-Control': 'private, max-age=31536000, immutable',
            'X-Content-Type-Options': 'nosniff',
        },
    )


def _build_image_url(request: Request, identifier: str, filename: str) -> str:
    """ブラウザから開く生成画像のURL。API_ROOT（ブラウザから見たAPIのURL）を優先する。"""
    base_url = (settings.API_ROOT or str(request.base_url)).rstrip('/')
    return f'{base_url}/{identifier}/images/{filename}'


def _resolve_image_model(prompt: Prompt, db: Session):
    image_model = getattr(prompt, 'use_image_model', None)
    if image_model:
        return image_model
    image_model_id = getattr(prompt, 'use_image_model_id', None)
    if image_model_id:
        return db.query(AIModel).filter(AIModel.id == image_model_id).first()
    return None


def _compose_prompt_with_history(*, system_message: Optional[str], history_messages: list, user_prompt: str) -> str:
    lines = []
    if system_message:
        lines.append(f'System: {system_message}')
    for message in history_messages:
        role = 'User'
        if isinstance(message, AIMessage):
            role = 'Assistant'
        elif isinstance(message, SystemMessage):
            role = 'System'
        text = _message_to_text(message.content)
        if text:
            lines.append(f'{role}: {text}')
    lines.append(f'User: {user_prompt}')
    return '\n'.join(lines)


def _message_to_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get('type') == 'text':
                    parts.append(item.get('text') or '')
            elif isinstance(item, str):
                parts.append(item)
        return '\n'.join([p for p in parts if p])
    return str(content) if content is not None else ''
