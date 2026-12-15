# batch-dispatcherのジョブをローカルのハンドラで実行する形にする。
#
# - batch_jobs.lambda_name（invoke先のLambda名）を handler_name（ローカルのハンドラ名）に改名し、
#   既存の値をハンドラ名に置き換える:
#     lambda_name='Gen2GoIndexer'                → 'knowledge_reindex'
#     job_nameがBATCH_CHAT_LOG_ANALYTICSで始まる  → 'chat_log_analytics'
#     job_nameがBATCH_MESSAGE_HISTORY_CLEANUPで始まる → 'message_history_cleanup'
#   どれにも当てはまらない値はそのまま残す（ディスパッチャーは「不明なハンドラ」として
#   実行失敗を記録する）。逆方向ではハンドラ名をLambda名に戻せないため、値は変えない。
# - batch_jobs.run_requested_at（即時実行要求時刻）を追加する。
# - 表示名（verbose_name・選択肢のラベル）をLambda前提でない表現に変える。

from django.db import migrations, models


def to_handler_names(apps, schema_editor):
    BatchJob = apps.get_model('console', 'BatchJob')
    for job in BatchJob.objects.all():
        name = job.job_name.upper()
        if job.handler_name == 'Gen2GoIndexer':
            job.handler_name = 'knowledge_reindex'
        elif name.startswith('BATCH_CHAT_LOG_ANALYTICS'):
            job.handler_name = 'chat_log_analytics'
        elif name.startswith('BATCH_MESSAGE_HISTORY_CLEANUP'):
            job.handler_name = 'message_history_cleanup'
        else:
            continue
        job.save(update_fields=['handler_name'])


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0079_remove_deep_research'),
    ]

    operations = [
        migrations.RenameField(
            model_name='batchjob',
            old_name='lambda_name',
            new_name='handler_name',
        ),
        migrations.AlterField(
            model_name='batchjob',
            name='handler_name',
            field=models.CharField(max_length=255, verbose_name='ハンドラ名'),
        ),
        migrations.RunPython(to_handler_names, migrations.RunPython.noop),
        migrations.AddField(
            model_name='batchjob',
            name='run_requested_at',
            field=models.DateTimeField(blank=True, null=True, verbose_name='即時実行要求時刻'),
        ),
        migrations.AlterField(
            model_name='batchjob',
            name='max_retry',
            field=models.IntegerField(default=1, verbose_name='再試行回数'),
        ),
        migrations.AlterField(
            model_name='batchjobrun',
            name='status',
            field=models.CharField(choices=[('invoked', '実行済み'), ('invoke_failed', '実行失敗'), ('skipped_locked', 'ロックによりスキップ')], max_length=20, verbose_name='ステータス'),
        ),
        migrations.AlterField(
            model_name='batchjobrun',
            name='invoke_request_id',
            field=models.CharField(blank=True, max_length=100, null=True, verbose_name='リクエストID'),
        ),
    ]
