from fastapi import APIRouter, Header, Path, Request, Query, status, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from uuid import uuid4, UUID
import os
from typing import Literal, Optional
from datetime import datetime, timezone
from database import get_db, SessionLocal, KnowledgeStore, KnowledgeDocument
from sqlalchemy.orm import Session
from models import (
    KnowledgeStoreResponse,
    KnowledgeDocumentSimpleResponse,
    KnowledgeDocumentDetailResponse,
    KnowledgeDocumentMutationResponse,
    ErrorResponse,
)
from util.log_util import LogUtil
from config import settings
from gen2go_platform.object_storage import get_s3_client
from gen2go_platform.queue.postgres import PostgresIndexJobQueue

router = APIRouter()

ALLOWED_SOURCE_TYPES = {'CSV', 'FILE', 'TEXT', 'IMAGE_DOC', 'URL', 'SITEMAP'}
FILE_REQUIRED_TYPES = {'CSV', 'FILE', 'IMAGE_DOC'}
URL_REQUIRED_TYPES = {'URL', 'SITEMAP'}

def _get_store_or_404(db: Session, store_identifier: str, x_api_key: str) -> KnowledgeStore:
    try:
        identifier_uuid = UUID(store_identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Store identifier is invalid UUID format')
    knowledge_store = db.query(KnowledgeStore).filter(KnowledgeStore.identifier == identifier_uuid, KnowledgeStore.deleted == False).first()
    if knowledge_store is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='KnowledgeStore not found')
    if x_api_key is None:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail='API Key required')
    if x_api_key != knowledge_store.api_key:
        raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail='API Key invalid')
    return knowledge_store


def _get_index_job_queue():
    # indexer_jobsテーブル（core/indexerの常駐ワーカーが処理する）。
    return PostgresIndexJobQueue(db_session_factory=SessionLocal)


def _enqueue_indexer_job(knowledge_store_identifier: str, source_type: str, job_id: str) -> None:
    queue = _get_index_job_queue()
    queue.enqueue({
        'knowledge_store_identifier': str(knowledge_store_identifier),
        'source_type': source_type,
        'job_id': str(job_id),
    })


def _upload_file_to_s3(file: UploadFile, store_identifier: str, document_identifier: str) -> tuple[str, str, str]:
    if not settings.S3_BUCKET_NAME:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail='S3 bucket is not configured')
    original_filename = file.filename or ''
    _, ext = os.path.splitext(original_filename)
    if not ext:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='File extension is required')
    stored_filename = f'{document_identifier}{ext}'
    s3_key = f'{store_identifier}/{document_identifier}/{stored_filename}'
    extra_args = {'ContentType': file.content_type} if file.content_type else None
    s3 = get_s3_client(settings)
    if extra_args:
        s3.upload_fileobj(file.file, settings.S3_BUCKET_NAME, s3_key, ExtraArgs=extra_args)
    else:
        s3.upload_fileobj(file.file, settings.S3_BUCKET_NAME, s3_key)
    return stored_filename, s3_key, original_filename


def _set_created_modified(doc: KnowledgeDocument) -> None:
    now = datetime.now(timezone.utc)
    if hasattr(doc, 'created_at') and getattr(doc, 'created_at') is None:
        doc.created_at = now
    if hasattr(doc, 'modified_at'):
        doc.modified_at = now


def _resolve_document_source(normalized_source_type: str, text: Optional[str], url: Optional[str]) -> Optional[str]:
    if normalized_source_type in URL_REQUIRED_TYPES:
        return url or text
    if normalized_source_type == 'TEXT':
        return text
    return None


def _build_document_source_fields(
    normalized_source_type: str,
    source_value: Optional[str],
    stored_filename: Optional[str] = None,
    original_filename: Optional[str] = None,
) -> tuple[Optional[str], Optional[str]]:
    if normalized_source_type in FILE_REQUIRED_TYPES:
        return stored_filename or '', original_filename or ''
    if normalized_source_type == 'TEXT':
        return '', source_value or ''
    if normalized_source_type in URL_REQUIRED_TYPES:
        return source_value or '', ''
    return '', ''


def _build_document_detail_response(knowledge_document: KnowledgeDocument) -> KnowledgeDocumentDetailResponse:
    return KnowledgeDocumentDetailResponse(
        identifier=str(knowledge_document.identifier),
        created_at=knowledge_document.created_at.isoformat(),
        modified_at=knowledge_document.modified_at.isoformat(),
        status=knowledge_document.status,
        source_type=knowledge_document.source_type,
        source=knowledge_document.source,
        text_source=knowledge_document.text_source,
        job_id=str(knowledge_document.job_id) if knowledge_document.job_id else None,
        indexer_last_error=knowledge_document.indexer_last_error,
    )


def _build_document_simple_response(knowledge_document: KnowledgeDocument) -> KnowledgeDocumentSimpleResponse:
    return KnowledgeDocumentSimpleResponse(
        identifier=str(knowledge_document.identifier),
        status=knowledge_document.status,
        source_type=knowledge_document.source_type,
        job_id=str(knowledge_document.job_id) if knowledge_document.job_id else None,
    )

@router.get(
    '/{store_identifier}',
    tags=['KnowledgeStore'],
    summary='ナレッジストア情報取得',
    description='ナレッジストアの情報を取得します。',
    response_model=KnowledgeStoreResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'プロンプトまたは生成結果が見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
)
def get_knowledge_store(
    request: Request,
    store_identifier: str = Path(description='ナレッジストア識別子をセットします。'),
    mode: Literal['simple', 'detail'] = Query(default='simple', description='documents のレスポンス形式。デフォルトは simple です。'),
    x_api_key: str = Header(default=None, description='ナレッジストアごとに発行されるAPIキーをセットします。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    """
    ナレッジストアの情報を取得します。
    """
    logger = log_util.get_logger(True)
    logger.info(f"get_knowledge_store called: store_identifier={store_identifier}")
    knowledge_store = _get_store_or_404(db, store_identifier, x_api_key)

    try:
        docs = db.query(KnowledgeDocument).filter(KnowledgeDocument.knowledge_store_id == knowledge_store.id, KnowledgeDocument.deleted == False).all()
        documents = [_build_document_simple_response(doc) for doc in docs]
        if mode == 'detail':
            documents = [_build_document_detail_response(doc) for doc in docs]
        response = KnowledgeStoreResponse(
            identifier=str(knowledge_store.identifier),
            name=knowledge_store.name,
            description=knowledge_store.description,
            status=knowledge_store.status,
            created_at=knowledge_store.created_at.isoformat(),
            modified_at=knowledge_store.modified_at.isoformat(),
            documents=documents,
        )
        return response

    except Exception as e:
        logger.error(f"Error getting knowledge store: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="サーバでの処理に問題が発生しました。"
        )

@router.get(
    '/{store_identifier}/documents/{document_identifier}',
    tags=['KnowledgeStore'],
    summary='ナレッジドキュメント詳細取得',
    description='ナレッジドキュメントの詳細を取得します。',
    response_model=KnowledgeDocumentDetailResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'プロンプトまたは生成結果が見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
)
def get_knowledge_document(
    request: Request,
    store_identifier: str = Path(description='ナレッジストア識別子をセットします。'),
    document_identifier: str = Path(description='ナレッジドキュメントの識別子をセットします。'),
    x_api_key: str = Header(default=None, description='ナレッジストアごとに発行されるAPIキーをセットします。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    """
    ナレッジドキュメントの詳細を取得します。
    """
    logger = log_util.get_logger(True)
    logger.info(f"get_knowledge_document called: store_identifier={store_identifier}, document_identifier={document_identifier}")

    knowledge_store = _get_store_or_404(db, store_identifier, x_api_key)

    # KnowledgeDocumentの取得
    try:
        document_identifier_uuid = UUID(document_identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Document identifier is invalid UUID format')
    knowledge_document = db.query(KnowledgeDocument).filter(
        KnowledgeDocument.knowledge_store_id == knowledge_store.id,
        KnowledgeDocument.identifier == document_identifier_uuid,
        KnowledgeDocument.deleted == False
    ).first()
    if knowledge_document is None:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={'detail': 'KnowledgeDocument not found'})
    try:
        response = _build_document_detail_response(knowledge_document)
        return response
    except Exception as e:
        logger.error(f"Error getting knowledge document detail: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="サーバでの処理に問題が発生しました。"
        )


@router.post(
    '/{store_identifier}/documents',
    tags=['KnowledgeStore'],
    summary='ナレッジドキュメント追加',
    description='ナレッジドキュメントを追加します。',
    status_code=status.HTTP_201_CREATED,
    response_model=KnowledgeDocumentMutationResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'ナレッジストアが見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
)
def create_knowledge_document(
    request: Request,
    store_identifier: str = Path(description='ナレッジストア識別子をセットします。'),
    source_type: str = Form(description='ドキュメントソース種別'),
    text: Optional[str] = Form(default=None, description='TEXTの場合の本文'),
    url: Optional[str] = Form(default=None, description='URL/SITEMAPの場合の対象URL'),
    file: Optional[UploadFile] = File(default=None, description='CSV/FILEの場合のファイル'),
    x_api_key: str = Header(default=None, description='ナレッジストアごとに発行されるAPIキーをセットします。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    logger = log_util.get_logger(True)
    logger.info(f"create_knowledge_document called: store_identifier={store_identifier}, source_type={source_type}")
    knowledge_store = _get_store_or_404(db, store_identifier, x_api_key)

    normalized_source_type = (source_type or '').upper()
    if normalized_source_type not in ALLOWED_SOURCE_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='source_type is not supported')

    if normalized_source_type in FILE_REQUIRED_TYPES and file is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='file is required for this source_type')
    source_value = _resolve_document_source(normalized_source_type, text, url)
    if normalized_source_type == 'TEXT' and not source_value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='text is required for TEXT source_type')
    if normalized_source_type in URL_REQUIRED_TYPES and not source_value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='url is required for this source_type')

    document_identifier = uuid4()
    job_id = uuid4()
    stored_filename = None
    original_filename = None

    try:
        if normalized_source_type in FILE_REQUIRED_TYPES:
            stored_filename, _, original_filename = _upload_file_to_s3(
                file=file,
                store_identifier=store_identifier,
                document_identifier=str(document_identifier),
            )

        source_field, text_source_field = _build_document_source_fields(
            normalized_source_type=normalized_source_type,
            source_value=source_value,
            stored_filename=stored_filename,
            original_filename=original_filename,
        )
        doc = KnowledgeDocument(
            identifier=document_identifier,
            knowledge_store_id=knowledge_store.id,
            status='PENDING',
            source_type=normalized_source_type,
            source=source_field,
            text_source=text_source_field,
            job_id=job_id,
            deleted=False,
        )
        if hasattr(knowledge_store, 'group_id') and hasattr(doc, 'group_id'):
            doc.group_id = knowledge_store.group_id
        _set_created_modified(doc)
        db.add(doc)
        db.flush()

        _enqueue_indexer_job(str(knowledge_store.identifier), normalized_source_type, str(job_id))

        return JSONResponse(
            status_code=status.HTTP_201_CREATED,
            content={
                'document_identifier': str(document_identifier),
                'job_id': str(job_id),
                'status': 'PENDING',
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating knowledge document: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="サーバでの処理に問題が発生しました。"
        )


@router.put(
    '/{store_identifier}/documents/{document_identifier}',
    tags=['KnowledgeStore'],
    summary='ナレッジドキュメント更新',
    description='ナレッジドキュメントを更新します。',
    response_model=KnowledgeDocumentMutationResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'ナレッジストア/ドキュメントが見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
)
def update_knowledge_document(
    request: Request,
    store_identifier: str = Path(description='ナレッジストア識別子をセットします。'),
    document_identifier: str = Path(description='ナレッジドキュメントの識別子をセットします。'),
    source_type: str = Form(description='ドキュメントソース種別'),
    text: Optional[str] = Form(default=None, description='TEXTの場合の本文'),
    url: Optional[str] = Form(default=None, description='URL/SITEMAPの場合の対象URL'),
    file: Optional[UploadFile] = File(default=None, description='CSV/FILEの場合のファイル'),
    x_api_key: str = Header(default=None, description='ナレッジストアごとに発行されるAPIキーをセットします。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    logger = log_util.get_logger(True)
    logger.info(f"update_knowledge_document called: store_identifier={store_identifier}, document_identifier={document_identifier}, source_type={source_type}")
    knowledge_store = _get_store_or_404(db, store_identifier, x_api_key)

    try:
        document_identifier_uuid = UUID(document_identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Document identifier is invalid UUID format')

    knowledge_document = db.query(KnowledgeDocument).filter(
        KnowledgeDocument.knowledge_store_id == knowledge_store.id,
        KnowledgeDocument.identifier == document_identifier_uuid,
        KnowledgeDocument.deleted == False
    ).first()
    if knowledge_document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='KnowledgeDocument not found')
    current_source_type = (getattr(knowledge_document, 'source_type', '') or '').upper()

    normalized_source_type = (source_type or '').upper()
    if normalized_source_type not in ALLOWED_SOURCE_TYPES:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='source_type is not supported')
    if current_source_type and normalized_source_type != current_source_type:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='source_type cannot be changed')
    if normalized_source_type in FILE_REQUIRED_TYPES and file is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='file is required for this source_type')
    source_value = _resolve_document_source(normalized_source_type, text, url)
    if normalized_source_type == 'TEXT' and not source_value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='text is required for TEXT source_type')
    if normalized_source_type in URL_REQUIRED_TYPES and not source_value:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='url is required for this source_type')

    job_id = uuid4()
    stored_filename = None
    original_filename = None
    try:
        if normalized_source_type in FILE_REQUIRED_TYPES:
            stored_filename, _, original_filename = _upload_file_to_s3(
                file=file,
                store_identifier=store_identifier,
                document_identifier=document_identifier,
            )

        knowledge_document.status = 'PENDING'
        knowledge_document.source_type = normalized_source_type
        source_field, text_source_field = _build_document_source_fields(
            normalized_source_type=normalized_source_type,
            source_value=source_value,
            stored_filename=stored_filename,
            original_filename=original_filename,
        )
        knowledge_document.source = source_field
        knowledge_document.text_source = text_source_field
        knowledge_document.job_id = job_id
        if hasattr(knowledge_document, 'modified_at'):
            knowledge_document.modified_at = datetime.now(timezone.utc)

        _enqueue_indexer_job(str(knowledge_store.identifier), normalized_source_type, str(job_id))

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                'document_identifier': str(knowledge_document.identifier),
                'job_id': str(job_id),
                'status': 'PENDING',
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating knowledge document: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="サーバでの処理に問題が発生しました。"
        )


@router.delete(
    '/{store_identifier}/documents/{document_identifier}',
    tags=['KnowledgeStore'],
    summary='ナレッジドキュメント削除',
    description='ナレッジドキュメントを削除します。',
    response_model=KnowledgeDocumentMutationResponse,
    responses={
        400: {'model': ErrorResponse, 'description': 'リクエストに問題がある場合'},
        402: {'model': ErrorResponse, 'description': 'APIキーがセットされていないか誤っている場合'},
        404: {'model': ErrorResponse, 'description': 'ナレッジストア/ドキュメントが見つからない場合'},
        500: {'model': ErrorResponse, 'description': 'サーバでの処理に問題が発生した場合'},
    },
)
def delete_knowledge_document(
    request: Request,
    store_identifier: str = Path(description='ナレッジストア識別子をセットします。'),
    document_identifier: str = Path(description='ナレッジドキュメントの識別子をセットします。'),
    x_api_key: str = Header(default=None, description='ナレッジストアごとに発行されるAPIキーをセットします。'),
    db: Session = Depends(get_db),
    log_util: LogUtil = Depends(LogUtil),
):
    logger = log_util.get_logger(True)
    logger.info(f"delete_knowledge_document called: store_identifier={store_identifier}, document_identifier={document_identifier}")
    knowledge_store = _get_store_or_404(db, store_identifier, x_api_key)

    try:
        document_identifier_uuid = UUID(document_identifier)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail='Document identifier is invalid UUID format')

    knowledge_document = db.query(KnowledgeDocument).filter(
        KnowledgeDocument.knowledge_store_id == knowledge_store.id,
        KnowledgeDocument.identifier == document_identifier_uuid,
        KnowledgeDocument.deleted == False
    ).first()
    if knowledge_document is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='KnowledgeDocument not found')

    job_id = uuid4()
    try:
        knowledge_document.status = 'DELETE_PENDING'
        knowledge_document.job_id = job_id
        if hasattr(knowledge_document, 'modified_at'):
            knowledge_document.modified_at = datetime.now(timezone.utc)
        _enqueue_indexer_job(str(knowledge_store.identifier), knowledge_document.source_type, str(job_id))
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                'document_identifier': str(knowledge_document.identifier),
                'job_id': str(job_id),
                'status': 'DELETE_PENDING',
            },
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting knowledge document: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="サーバでの処理に問題が発生しました。"
        )
