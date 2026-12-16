# 各環境で追加するAIモデルのidを200から振る。
#
# 199以下のidは、初期データ（seed_ai_models）や import_ai_models で、idを保って取り込む
# モデル用に空けておく。既に200以上のidがあれば、その次から振る。
# 値は console/ai_model_transfer.py の LOCAL_ID_START と合わせる。

from django.db import migrations

LOCAL_ID_START = 200


def set_id_start(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != 'postgresql':
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT setval(pg_get_serial_sequence('ai_models', 'id'), "
            "GREATEST(COALESCE(MAX(id), 0), %s), true) FROM ai_models",
            [LOCAL_ID_START - 1],
        )


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0082_remove_stripe_fields'),
    ]

    operations = [
        migrations.RunPython(set_id_start, migrations.RunPython.noop),
    ]
