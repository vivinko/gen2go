"""データ移行ジョブの実行（ワーカーから呼ぶ）。"""

import datetime
import logging
import os
import tempfile
import time
from typing import Optional

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from console.models import GroupMemberRole, GroupProfile
from core.storage_config import get_indexer_s3_bucket_name, get_s3_client

from . import format as fmt
from .exporter import ExportOptions, export_group
from .format import FormatError
from .importer import GroupImporter, ImportAborted
from .knowledge import KnowledgeImporter
from .logs import LogImporter
from .models import DataTransferJob
from .reader import ExportReader
from .sources.oss import OssSource

logger = logging.getLogger(__name__)

EXPORT_KEY_PREFIX = 'exports'
IMPORT_KEY_PREFIX = 'imports'
# 処理中のジョブが、この時間更新されなければ中断したとみなす
STALE_AFTER = datetime.timedelta(minutes=30)
_HEARTBEAT_INTERVAL = 5.0


class JobError(Exception):
    """利用者に見せてよい理由でジョブを失敗にするときの例外。"""


def claim_next_job() -> Optional[DataTransferJob]:
    """待機中のジョブを1件取り出し、処理中にして返す。複数のワーカーが同時に取り出さないようにする。"""
    with transaction.atomic():
        job = (
            DataTransferJob.objects.select_for_update(skip_locked=True)
            .filter(status=DataTransferJob.STATUS_PENDING)
            .order_by('created_at')
            .first()
        )
        if job is None:
            return None
        now = timezone.now()
        job.status = DataTransferJob.STATUS_RUNNING
        job.started_at = now
        job.heartbeat_at = now
        job.save(update_fields=['status', 'started_at', 'heartbeat_at'])
        return job


def run_job(job: DataTransferJob) -> None:
    try:
        if job.kind == DataTransferJob.KIND_EXPORT:
            run_export(job)
        elif job.kind == DataTransferJob.KIND_IMPORT:
            if (job.options or {}).get('phase') == DataTransferJob.PHASE_IMPORT:
                run_import(job)
            else:
                run_import_validation(job)
        else:
            raise JobError(f'対応していない種類のジョブです: {job.kind}')
    except (JobError, ImportAborted) as exc:
        _fail(job, str(exc))
    except FormatError as exc:
        _fail(job, f'ファイルの内容が正しくありません: {exc}')
    except Exception:
        logger.exception('data transfer job %s failed', job.identifier)
        _fail(job, '処理中にエラーが発生しました。時間をおいて再度お試しください。解決しない場合は管理者にお問い合わせください。')


def _fail(job: DataTransferJob, message: str) -> None:
    DataTransferJob.objects.filter(pk=job.pk).update(
        status=DataTransferJob.STATUS_FAILED,
        error=message,
        finished_at=timezone.now(),
    )


class _Progress:
    """進捗をジョブに記録する（数秒に1回だけ保存する）。"""

    def __init__(self, job: DataTransferJob) -> None:
        self._job = job
        self._last_saved = 0.0
        self._state: dict = {}

    def __call__(self, stage: str, count: int) -> None:
        self._state['stage'] = stage
        if count:
            self._state[stage] = count
        now = time.monotonic()
        if stage == 'done' or now - self._last_saved >= _HEARTBEAT_INTERVAL:
            self._last_saved = now
            DataTransferJob.objects.filter(pk=self._job.pk).update(
                progress=dict(self._state), heartbeat_at=timezone.now(),
            )


def export_options(job: DataTransferJob) -> ExportOptions:
    options = job.options or {}
    return ExportOptions(
        include_members=bool(options.get('include_members', True)),
        include_password_hashes=bool(options.get('include_password_hashes', False)),
        include_vectors=bool(options.get('include_vectors', True)),
        include_logs=bool(options.get('include_logs', True)),
        logs_since=fmt.parse_iso(options.get('logs_since')),
    )


def can_export_group(user, group) -> bool:
    """グループをエクスポートできるか。

    グループのオーナーと、そのグループにプロンプト作成者として参加しているスーパーユーザーに許可する。
    """
    if user is None or group is None:
        return False
    profile = GroupProfile.objects.filter(group=group).first()
    if profile is None:
        return False
    if profile.owner_user_id == user.pk:
        return True
    if not user.is_superuser or not group.user_set.filter(pk=user.pk).exists():
        return False
    role = GroupMemberRole.objects.filter(group=group, user=user).values_list('role', flat=True).first()
    # 権限の行がないメンバーは、画面と同じくプロンプト作成者として扱う
    return (role or 'CREATOR') == 'CREATOR'


def export_file_name(group_name: str, at: datetime.datetime) -> str:
    stamp = timezone.localtime(at).strftime('%Y%m%d-%H%M%S')
    return f'gen2go-export-{fmt.safe_name(group_name, "group")}-{stamp}.zip'


def run_export(job: DataTransferJob) -> None:
    group = job.group
    if group is None:
        raise JobError('グループが削除されています。')
    if not can_export_group(job.requested_by, group):
        raise JobError('このグループをエクスポートする権限がありません。')
    profile = GroupProfile.objects.get(group=group)

    options = export_options(job)
    source = OssSource(group, options)
    work_dir = settings.TRANSFER_WORK_DIR or None
    fd, path = tempfile.mkstemp(prefix='gen2go-export-', suffix='.zip', dir=work_dir)
    os.close(fd)
    try:
        summary = export_group(source, path, options, source_kind='oss', progress=_Progress(job))
        size = os.path.getsize(path)
        key = f'{EXPORT_KEY_PREFIX}/{group.pk}/{job.identifier}.zip'
        get_s3_client().upload_file(path, get_indexer_s3_bucket_name(), key, ExtraArgs={'ContentType': 'application/zip'})
    finally:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass

    now = timezone.now()
    DataTransferJob.objects.filter(pk=job.pk).update(
        status=DataTransferJob.STATUS_SUCCEEDED,
        object_key=key,
        file_name=export_file_name(profile.name or group.name, job.created_at or now),
        size=size,
        result=summary,
        finished_at=now,
        heartbeat_at=now,
        expires_at=now + datetime.timedelta(days=settings.TRANSFER_EXPORT_RETENTION_DAYS),
    )


def import_object_key(job: DataTransferJob) -> str:
    return f'{IMPORT_KEY_PREFIX}/{job.group_id}/{job.identifier}.zip'


def _check_import_owner(job: DataTransferJob) -> None:
    profile = GroupProfile.objects.filter(group=job.group).first() if job.group_id else None
    if profile is None or profile.owner_user_id != job.requested_by_id:
        raise JobError('インポートできるのは、取り込み先のグループのオーナーだけです。')


def _download_import(job: DataTransferJob) -> str:
    """アップロードされたZIPを作業用の一時ファイルに取り出す。パスを返す（呼び出し側で消す）。"""
    fd, path = tempfile.mkstemp(prefix='gen2go-import-', suffix='.zip', dir=settings.TRANSFER_WORK_DIR or None)
    os.close(fd)
    try:
        get_s3_client().download_file(get_indexer_s3_bucket_name(), job.object_key, path)
    except Exception:
        os.remove(path)
        raise
    return path


def _importer(reader: ExportReader, job: DataTransferJob) -> GroupImporter:
    return GroupImporter(reader, job.group, job.requested_by, smtp_enabled=bool(settings.EMAIL_HOST))


def run_import_validation(job: DataTransferJob) -> None:
    """ZIPを検証し、取り込む前に見せる内容を作る。利用者の確認を待つ状態にする。"""
    _check_import_owner(job)
    path = _download_import(job)
    try:
        with ExportReader(path, max_uncompressed_size=settings.TRANSFER_IMPORT_MAX_UNCOMPRESSED_SIZE) as reader:
            preview = _importer(reader, job).preview()
    finally:
        os.remove(path)
    DataTransferJob.objects.filter(pk=job.pk).update(
        status=DataTransferJob.STATUS_CONFIRM,
        result={'preview': preview},
        heartbeat_at=timezone.now(),
    )


def run_import(job: DataTransferJob) -> None:
    _check_import_owner(job)
    path = _download_import(job)
    try:
        with ExportReader(path, max_uncompressed_size=settings.TRANSFER_IMPORT_MAX_UNCOMPRESSED_SIZE) as reader:
            progress = _Progress(job)
            result = _importer(reader, job).run()
            progress('knowledge', 0)
            KnowledgeImporter(
                reader, result, s3=get_s3_client(), bucket=get_indexer_s3_bucket_name(), progress=progress,
            ).run()
            LogImporter(reader, result, job.group, progress=progress).run()
            progress('done', 0)
    finally:
        os.remove(path)
    summary = (job.result or {}) | result.summary()
    if result.initial_passwords:
        summary['initial_passwords'] = encrypt_secret(result.initial_passwords)
    _delete_object(job.object_key)
    now = timezone.now()
    DataTransferJob.objects.filter(pk=job.pk).update(
        status=DataTransferJob.STATUS_SUCCEEDED,
        result=summary,
        object_key='',
        finished_at=now,
        heartbeat_at=now,
    )


def encrypt_secret(value) -> str:
    """一度だけ画面に出す値（初期パスワード）を、ジョブに暗号化して置く。"""
    import json
    from cryptography.fernet import Fernet
    return Fernet(settings.SERIALIZE_KEY).encrypt(json.dumps(value).encode()).decode()


def decrypt_secret(token: str):
    import json
    from cryptography.fernet import Fernet, InvalidToken
    try:
        return json.loads(Fernet(settings.SERIALIZE_KEY).decrypt(token.encode()))
    except InvalidToken:
        return None


def _delete_object(key: str) -> None:
    if not key:
        return
    try:
        get_s3_client().delete_object(Bucket=get_indexer_s3_bucket_name(), Key=key)
    except Exception:
        logger.exception('failed to delete %s', key)


def fail_stale_jobs() -> int:
    """更新の止まった処理中のジョブ（ワーカーが落ちたなど）を失敗にする。"""
    limit = timezone.now() - STALE_AFTER
    return DataTransferJob.objects.filter(
        status=DataTransferJob.STATUS_RUNNING, heartbeat_at__lt=limit,
    ).update(
        status=DataTransferJob.STATUS_FAILED,
        error='処理が中断されました。もう一度やり直してください。',
        finished_at=timezone.now(),
    )


def expire_old_exports() -> int:
    """保存期限を過ぎたエクスポートファイルを削除する。"""
    now = timezone.now()
    expired = DataTransferJob.objects.filter(
        kind=DataTransferJob.KIND_EXPORT,
        status=DataTransferJob.STATUS_SUCCEEDED,
        expires_at__lt=now,
    )
    count = 0
    s3 = None
    for job in expired:
        if job.object_key:
            if s3 is None:
                s3 = get_s3_client()
            try:
                s3.delete_object(Bucket=get_indexer_s3_bucket_name(), Key=job.object_key)
            except Exception:
                logger.exception('failed to delete expired export %s', job.object_key)
                continue
        DataTransferJob.objects.filter(pk=job.pk).update(status=DataTransferJob.STATUS_EXPIRED, object_key='')
        count += 1
    return count


def expire_old_imports() -> int:
    """取り込まなかったアップロード（確認待ち・失敗・取り消し・アップロード途中）を、保存期限を過ぎたら削除する。"""
    limit = timezone.now() - datetime.timedelta(days=settings.TRANSFER_EXPORT_RETENTION_DAYS)
    jobs_to_expire = DataTransferJob.objects.filter(
        kind=DataTransferJob.KIND_IMPORT,
        status__in=(DataTransferJob.STATUS_UPLOADING, DataTransferJob.STATUS_CONFIRM,
                    DataTransferJob.STATUS_FAILED, DataTransferJob.STATUS_CANCELLED),
        created_at__lt=limit,
    ).exclude(object_key='')
    count = 0
    for job in jobs_to_expire:
        upload_id = (job.progress or {}).get('upload_id')
        if job.status == DataTransferJob.STATUS_UPLOADING and upload_id:
            try:
                get_s3_client().abort_multipart_upload(
                    Bucket=get_indexer_s3_bucket_name(), Key=job.object_key, UploadId=upload_id,
                )
            except Exception:
                logger.exception('failed to abort upload %s', job.object_key)
        else:
            _delete_object(job.object_key)
        DataTransferJob.objects.filter(pk=job.pk).update(status=DataTransferJob.STATUS_EXPIRED, object_key='')
        count += 1
    return count
