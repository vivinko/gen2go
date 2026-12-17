import uuid

from django.conf import settings
from django.contrib.auth.models import Group
from django.db import models


class DataTransferJob(models.Model):
    """グループのエクスポート・インポートのジョブ。

    画面から登録し、常駐するワーカー（manage.py run_transfer_worker）が1件ずつ処理する。
    """
    KIND_EXPORT = 'export'
    KIND_IMPORT = 'import'
    KIND_CHOICES = (
        (KIND_EXPORT, 'エクスポート'),
        (KIND_IMPORT, 'インポート'),
    )

    STATUS_UPLOADING = 'uploading'
    STATUS_PENDING = 'pending'
    STATUS_RUNNING = 'running'
    STATUS_CONFIRM = 'confirm'
    STATUS_SUCCEEDED = 'succeeded'
    STATUS_FAILED = 'failed'
    STATUS_CANCELLED = 'cancelled'
    STATUS_EXPIRED = 'expired'
    STATUS_CHOICES = (
        (STATUS_UPLOADING, 'アップロード中'),
        (STATUS_PENDING, '待機中'),
        (STATUS_RUNNING, '処理中'),
        (STATUS_CONFIRM, '確認待ち'),
        (STATUS_SUCCEEDED, '完了'),
        (STATUS_FAILED, '失敗'),
        (STATUS_CANCELLED, '取り消し'),
        (STATUS_EXPIRED, '期限切れ'),
    )
    # 同じグループで同時に1つまでにする状態
    ACTIVE_STATUSES = (STATUS_UPLOADING, STATUS_PENDING, STATUS_RUNNING, STATUS_CONFIRM)

    # インポートの段階（options['phase']）。ZIPの検証 → 利用者の確認 → 取り込み
    PHASE_VALIDATE = 'validate'
    PHASE_IMPORT = 'import'

    identifier = models.UUIDField(default=uuid.uuid4, unique=True, editable=False, verbose_name='ジョブ識別子')
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, verbose_name='種類')
    group = models.ForeignKey(Group, null=True, blank=True, on_delete=models.CASCADE, verbose_name='グループ')
    requested_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, verbose_name='依頼したユーザー')
    options = models.JSONField(default=dict, blank=True, verbose_name='選択項目')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_PENDING, verbose_name='状態')
    progress = models.JSONField(default=dict, blank=True, verbose_name='進捗')
    result = models.JSONField(default=dict, blank=True, verbose_name='結果')
    object_key = models.CharField(max_length=255, blank=True, default='', verbose_name='ファイルのオブジェクトキー')
    file_name = models.CharField(max_length=255, blank=True, default='', verbose_name='ファイル名')
    size = models.BigIntegerField(null=True, blank=True, verbose_name='ファイルサイズ')
    error = models.TextField(blank=True, default='', verbose_name='エラー')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    started_at = models.DateTimeField(null=True, blank=True, verbose_name='開始日時')
    finished_at = models.DateTimeField(null=True, blank=True, verbose_name='終了日時')
    heartbeat_at = models.DateTimeField(null=True, blank=True, verbose_name='最終更新日時（処理中）')
    expires_at = models.DateTimeField(null=True, blank=True, verbose_name='ファイルの保存期限')

    class Meta:
        db_table = 'data_transfer_jobs'
        indexes = [
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['group', 'kind', '-created_at']),
        ]
        verbose_name = 'データ移行ジョブ'
        verbose_name_plural = 'データ移行ジョブ'

    @property
    def is_active(self) -> bool:
        return self.status in self.ACTIVE_STATUSES
