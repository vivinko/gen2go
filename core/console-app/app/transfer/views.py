import json
import logging

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.utils import get_current_group, get_group_name
from console.models import GroupProfile
from core.storage_config import get_indexer_s3_bucket_name, get_s3_client

from .forms import ExportForm
from .jobs import can_export_group, decrypt_secret
from .models import DataTransferJob

logger = logging.getLogger(__name__)

_RECENT_JOBS = 10


def _owned_group(request):
    """現在のグループと、そのGroupProfileを返す。オーナーでなければ PermissionDenied。"""
    group = get_current_group(request)
    profile = GroupProfile.objects.filter(group=group).first()
    if profile is None or profile.owner_user_id != request.user.pk:
        raise PermissionDenied
    return group, profile


def _exportable_group(request):
    """現在のグループを返す。エクスポートできなければ PermissionDenied。"""
    group = get_current_group(request)
    if not can_export_group(request.user, group):
        raise PermissionDenied
    return group


@login_required
def export_index(request):
    group = _exportable_group(request)
    jobs = DataTransferJob.objects.filter(group=group, kind=DataTransferJob.KIND_EXPORT)

    if request.method == 'POST':
        form = ExportForm(request.POST)
        if form.is_valid():
            if jobs.filter(status__in=DataTransferJob.ACTIVE_STATUSES).exists():
                messages.warning(request, '処理中のエクスポートがあります。終わってから、もう一度お試しください。')
            else:
                DataTransferJob.objects.create(
                    kind=DataTransferJob.KIND_EXPORT,
                    group=group,
                    requested_by=request.user,
                    options=form.to_options(),
                )
                messages.success(request, 'エクスポートを開始しました。完了すると、下の一覧からダウンロードできます。')
            return redirect(reverse('group_export'))
    else:
        form = ExportForm()

    recent = list(jobs.select_related('requested_by').order_by('-created_at')[:_RECENT_JOBS])
    return render(request, 'transfer/export.html', {
        'form': form,
        'jobs': recent,
        'has_active_job': any(job.is_active for job in recent),
        'group_name': get_group_name(group),
    })


@login_required
def export_download(request, identifier):
    group = _exportable_group(request)
    job = get_object_or_404(
        DataTransferJob,
        identifier=identifier,
        group=group,
        kind=DataTransferJob.KIND_EXPORT,
        status=DataTransferJob.STATUS_SUCCEEDED,
    )
    if job.requested_by_id != request.user.pk or not job.object_key:
        raise Http404
    body = get_s3_client().get_object(Bucket=get_indexer_s3_bucket_name(), Key=job.object_key)['Body']
    response = FileResponse(body, as_attachment=True, filename=job.file_name, content_type='application/zip')
    if job.size is not None:
        response['Content-Length'] = str(job.size)
    return response


# --- インポート ------------------------------------------------------------------
#
# ZIPはブラウザから分割して送り、オブジェクトストレージのマルチパートアップロードで
# 組み立てる（1回のリクエストを短くし、大きなファイルでもタイムアウトしないようにするため）。
#   1. import_upload_start:    ジョブを作り、マルチパートアップロードを始める
#   2. import_upload_part:     分割した1つを送る（順番に）
#   3. import_upload_complete: 組み立てて、ワーカーに検証を頼む
# ワーカーが検証を終えると「確認待ち」になり、利用者が内容を見てから取り込みを始める。

IMPORT_PART_SIZE = 8 * 1024 * 1024


def _import_job(request, identifier, group):
    job = get_object_or_404(DataTransferJob, identifier=identifier, group=group, kind=DataTransferJob.KIND_IMPORT)
    if job.requested_by_id != request.user.pk:
        raise Http404
    return job


def _abort_upload(job):
    upload_id = (job.progress or {}).get('upload_id')
    s3 = get_s3_client()
    bucket = get_indexer_s3_bucket_name()
    try:
        if job.status == DataTransferJob.STATUS_UPLOADING and upload_id:
            s3.abort_multipart_upload(Bucket=bucket, Key=job.object_key, UploadId=upload_id)
        elif job.object_key:
            s3.delete_object(Bucket=bucket, Key=job.object_key)
    except Exception:
        logger.exception('failed to remove upload %s', job.object_key)


@login_required
def import_index(request):
    group, _ = _owned_group(request)
    jobs = (
        DataTransferJob.objects.filter(group=group, kind=DataTransferJob.KIND_IMPORT)
        .exclude(status=DataTransferJob.STATUS_UPLOADING)
        .order_by('-created_at')[:_RECENT_JOBS]
    )
    active = DataTransferJob.objects.filter(
        group=group, kind=DataTransferJob.KIND_IMPORT,
        status__in=(DataTransferJob.STATUS_PENDING, DataTransferJob.STATUS_RUNNING, DataTransferJob.STATUS_CONFIRM),
    ).first()
    return render(request, 'transfer/import.html', {
        'jobs': jobs,
        'active_job': active,
        'group_name': get_group_name(group),
        'part_size': IMPORT_PART_SIZE,
        'max_size': settings.TRANSFER_IMPORT_MAX_SIZE,
    })


@login_required
@require_POST
def import_upload_start(request):
    group, _ = _owned_group(request)
    try:
        body = json.loads(request.body or b'{}')
        size = int(body.get('size'))
        name = str(body.get('name') or '')[:255]
    except (ValueError, TypeError):
        return JsonResponse({'error': 'ファイルの情報が正しくありません。'}, status=400)
    if size <= 0 or size > settings.TRANSFER_IMPORT_MAX_SIZE:
        return JsonResponse({'error': f'アップロードできるのは {settings.TRANSFER_IMPORT_MAX_SIZE // (1024 * 1024)}MB までです。'}, status=400)
    jobs = DataTransferJob.objects.filter(group=group, kind=DataTransferJob.KIND_IMPORT)
    # 途中で止まったアップロードは取り消す
    for stale in jobs.filter(status=DataTransferJob.STATUS_UPLOADING):
        _abort_upload(stale)
        DataTransferJob.objects.filter(pk=stale.pk).update(status=DataTransferJob.STATUS_CANCELLED, object_key='')
    if jobs.filter(status__in=DataTransferJob.ACTIVE_STATUSES).exists():
        return JsonResponse({'error': '処理中または確認待ちのインポートがあります。終わらせるか取り消してから、もう一度お試しください。'}, status=409)

    job = DataTransferJob(kind=DataTransferJob.KIND_IMPORT, group=group, requested_by=request.user,
                          status=DataTransferJob.STATUS_UPLOADING, file_name=name, size=size,
                          options={'phase': DataTransferJob.PHASE_VALIDATE})
    job.object_key = f'imports/{group.pk}/{job.identifier}.zip'
    upload = get_s3_client().create_multipart_upload(
        Bucket=get_indexer_s3_bucket_name(), Key=job.object_key, ContentType='application/zip',
    )
    job.progress = {'upload_id': upload['UploadId'], 'parts': [], 'received': 0}
    job.save()
    return JsonResponse({'id': str(job.identifier), 'part_size': IMPORT_PART_SIZE})


@login_required
@require_POST
def import_upload_part(request, identifier):
    group, _ = _owned_group(request)
    job = _import_job(request, identifier, group)
    if job.status != DataTransferJob.STATUS_UPLOADING:
        return JsonResponse({'error': 'このアップロードは終わっています。'}, status=409)
    try:
        number = int(request.GET.get('part', ''))
    except ValueError:
        return JsonResponse({'error': 'part が正しくありません。'}, status=400)
    progress = job.progress
    if number != len(progress['parts']) + 1:
        return JsonResponse({'error': '送る順番が正しくありません。'}, status=400)
    # request.body は大きさの上限（DATA_UPLOAD_MAX_MEMORY_SIZE）にかかるので、直接読む
    data = request.read(IMPORT_PART_SIZE + 1)
    if not data or len(data) > IMPORT_PART_SIZE or progress['received'] + len(data) > job.size:
        return JsonResponse({'error': '送られたデータの大きさが正しくありません。'}, status=400)
    part = get_s3_client().upload_part(
        Bucket=get_indexer_s3_bucket_name(), Key=job.object_key, UploadId=progress['upload_id'],
        PartNumber=number, Body=data,
    )
    progress['parts'].append({'PartNumber': number, 'ETag': part['ETag']})
    progress['received'] += len(data)
    DataTransferJob.objects.filter(pk=job.pk).update(progress=progress)
    return JsonResponse({'received': progress['received']})


@login_required
@require_POST
def import_upload_complete(request, identifier):
    group, _ = _owned_group(request)
    job = _import_job(request, identifier, group)
    progress = job.progress
    if job.status != DataTransferJob.STATUS_UPLOADING or progress.get('received') != job.size:
        return JsonResponse({'error': 'アップロードが終わっていません。'}, status=400)
    get_s3_client().complete_multipart_upload(
        Bucket=get_indexer_s3_bucket_name(), Key=job.object_key, UploadId=progress['upload_id'],
        MultipartUpload={'Parts': progress['parts']},
    )
    DataTransferJob.objects.filter(pk=job.pk).update(status=DataTransferJob.STATUS_PENDING, progress={})
    return JsonResponse({'url': reverse('group_import_detail', args=[job.identifier])})


@login_required
def import_detail(request, identifier):
    group, _ = _owned_group(request)
    job = _import_job(request, identifier, group)
    initial_passwords = None
    token = (job.result or {}).get('initial_passwords')
    if job.status == DataTransferJob.STATUS_SUCCEEDED and token:
        # 初期パスワードは一度だけ表示し、すぐに消す
        initial_passwords = decrypt_secret(token)
        result = dict(job.result)
        result.pop('initial_passwords')
        result['initial_passwords_shown'] = True
        DataTransferJob.objects.filter(pk=job.pk).update(result=result)
    reset_users = []
    if job.status == DataTransferJob.STATUS_SUCCEEDED:
        ids = (job.result or {}).get('password_reset_user_ids') or []
        reset_users = list(get_user_model().objects.filter(pk__in=ids).order_by('username'))
    return render(request, 'transfer/import_detail.html', {
        'job': job,
        'preview': (job.result or {}).get('preview'),
        'initial_passwords': initial_passwords,
        'reset_users': reset_users,
        'reset_sent': (job.result or {}).get('password_reset_sent', False),
        'group_name': get_group_name(group),
    })


@login_required
@require_POST
def import_confirm(request, identifier):
    group, _ = _owned_group(request)
    job = _import_job(request, identifier, group)
    if job.status != DataTransferJob.STATUS_CONFIRM:
        messages.warning(request, 'このインポートは確認待ちではありません。')
    else:
        options = dict(job.options or {})
        options['phase'] = DataTransferJob.PHASE_IMPORT
        DataTransferJob.objects.filter(pk=job.pk, status=DataTransferJob.STATUS_CONFIRM).update(
            status=DataTransferJob.STATUS_PENDING, options=options,
        )
        messages.success(request, 'インポートを開始しました。')
    return redirect(reverse('group_import_detail', args=[job.identifier]))


@login_required
@require_POST
def import_cancel(request, identifier):
    group, _ = _owned_group(request)
    job = _import_job(request, identifier, group)
    if job.status in (DataTransferJob.STATUS_UPLOADING, DataTransferJob.STATUS_CONFIRM, DataTransferJob.STATUS_FAILED):
        _abort_upload(job)
        DataTransferJob.objects.filter(pk=job.pk).update(status=DataTransferJob.STATUS_CANCELLED, object_key='')
        messages.success(request, 'インポートを取り消しました。')
    else:
        messages.warning(request, 'このインポートは取り消せません。')
    return redirect(reverse('group_import'))


@login_required
@require_POST
def import_send_password_reset(request, identifier):
    from allauth.account.forms import ResetPasswordForm

    group, _ = _owned_group(request)
    job = _import_job(request, identifier, group)
    result = dict(job.result or {})
    if job.status != DataTransferJob.STATUS_SUCCEEDED or result.get('password_reset_sent'):
        return redirect(reverse('group_import_detail', args=[job.identifier]))
    users = get_user_model().objects.filter(pk__in=result.get('password_reset_user_ids') or [])
    sent = 0
    for user in users:
        if not user.email or user.has_usable_password():
            continue
        form = ResetPasswordForm(data={'email': user.email})
        if form.is_valid():
            form.save(request)
            sent += 1
    result['password_reset_sent'] = True
    DataTransferJob.objects.filter(pk=job.pk).update(result=result)
    messages.success(request, f'{sent}人にパスワード再設定のメールを送りました。')
    return redirect(reverse('group_import_detail', args=[job.identifier]))
