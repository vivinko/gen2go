# Deep Research機能の削除。
#
# - Prompt.use_ai_app='DR'（Deep Researchモード）の選択肢を削除したため、
#   既存のDRプロンプトはシンプルモード（'TEXT'）へ移す。DRモードは、Deep Researchが
#   無効な場合はシンプルモードと同じ挙動（aiApp=false）だったため、表示上の差はない。
#   元に戻すときに、どのプロンプトがDRだったかは区別できないため、逆方向は何もしない。
# - SearchEngine.deep_research_search_apiを削除する。逆方向のマイグレーションでは
#   列が復元される（値は戻らない）。

from django.db import migrations


def dr_prompts_to_text(apps, schema_editor):
    Prompt = apps.get_model('console', 'Prompt')
    Prompt.objects.filter(use_ai_app='DR').update(use_ai_app='TEXT')


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0078_compute_jobs_queue_table'),
    ]

    operations = [
        migrations.RunPython(dr_prompts_to_text, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name='searchengine',
            name='deep_research_search_api',
        ),
    ]
