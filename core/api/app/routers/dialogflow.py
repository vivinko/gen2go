from fastapi import APIRouter, Depends, HTTPException, Request, Path, Header, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from typing import Optional
from uuid import UUID
import json
from database import get_db, Prompt
from models import *
from util.model_util import ModelUtil
from util.log_util import LogUtil
from util.rag_util import RagUtil
from util.tool_util import ToolUtil
from util.data_util import *
from routers.core import generate

router = APIRouter()

@router.post('/{identifier}/dialog', include_in_schema=False)
async def dialog(
    request: Request,
    identifier: str = Path(description='プロンプト識別子をセットします。'),
    x_api_key: Optional[str] = Header(description='プロンプトごとに発行されるAPIキーをセットします。'),
    db: Session = Depends(get_db),
    model_util: ModelUtil = Depends(ModelUtil),
    rag_util: RagUtil = Depends(RagUtil),
    log_util: LogUtil = Depends(LogUtil),
    tool_util: ToolUtil = Depends(ToolUtil)):

    logger = log_util.get_logger()

    # Promptの取得
    try:
        identifier_uuid = UUID(identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Identifier is invalid UUID format')
    prompt = db.query(Prompt).filter(Prompt.identifier == identifier_uuid).first()
    if prompt is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'Prompt not found'})

    # APIキーの確認
    if x_api_key is None:
        return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key required'})
    if x_api_key != prompt.api_key:
        return JSONResponse(status_code=status.HTTP_402_PAYMENT_REQUIRED, content={'detail': 'API Key invalid'})

    payload = await request.json()
    logger.debug(json.dumps(payload, indent=2, ensure_ascii=False))

    mode = None
    user_expression = ''
    session_id = None
    if 'text' in payload:
        mode = 'CX'
        user_expression = payload['text']
        session_id = payload['sessionInfo']['session']
    elif 'queryResult' in payload:
        mode = 'ES'
        user_expression = payload['queryResult']['queryText']
        #session_id = payload['session']
    else:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={'detail': 'user experssion not found!'})

    query = GenerateQuery(
        prompt=user_expression,
        session=True,
        session_id=session_id,
        debug=True,
    )
    response = await generate(request, query, identifier, x_api_key, db=db, model_util=model_util, rag_util=rag_util, log_util=log_util, tool_util=tool_util)

    result = {}
    if mode == 'CX':
        result = {
            'sessionInfo': payload['sessionInfo'],
            'fulfillmentResponse': {
                'messages': [
                    {
                        'text': {
                            'text': [
                                response['ai_message']
                            ]
                        }
                    }
                ],
                'mergeBehavior': 'REPLACE'
            }
        }
    elif mode == 'ES':
        result = {
            'fulfillment_messages': [
                {
                    'text': {
                        'text': [
                            response['ai_message']
                        ]
                    }
                }
            ]
        }
    logger.debug(json.dumps(result, indent=2, ensure_ascii=False))
    return result
