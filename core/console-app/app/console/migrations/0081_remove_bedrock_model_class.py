# Bedrock（AWS）のモデルクラスを削除する。
#
# - AIModel.ai_model_classの選択肢から'BEDROCK'を削除する。
# - 既存のBEDROCKモデルは、core/apiが呼び出せなくなる（model_util.pyの分岐を削除した）ため
#   enabled=Falseにする。行自体は削除しない（プロンプトなどから外部キーで参照されている
#   可能性があるため）。ai_model_classの値'BEDROCK'もそのまま残る。
#   逆方向では、どのモデルが元々有効だったか区別できないため、enabledは戻さない。

from django.db import migrations, models


def disable_bedrock_models(apps, schema_editor):
    AIModel = apps.get_model('console', 'AIModel')
    AIModel.objects.filter(ai_model_class='BEDROCK').update(enabled=False)


class Migration(migrations.Migration):

    dependencies = [
        ('console', '0080_batchjob_handler_name'),
    ]

    operations = [
        migrations.RunPython(disable_bedrock_models, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='aimodel',
            name='ai_model_class',
            field=models.CharField(choices=[('OPENAI', 'OpenAI'), ('OPENAI_REASONING', 'OpenAI (Reasoning)'), ('AZURE_OPENAI', 'Azure OpenAI'), ('GOOGLE', 'Google'), ('ANTHROPIC', 'Anthropic'), ('GROQ', 'Groq'), ('COHERE', 'Cohere'), ('LLAMA_CPP', 'Llama.cpp')], default='OPENAI', max_length=20, verbose_name='モデルクラス'),
        ),
    ]
