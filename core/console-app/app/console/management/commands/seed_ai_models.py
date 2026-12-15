"""初期AIモデルを登録する管理コマンド。

Docker Composeの起動時（console-migrateサービス）に、マイグレーションの後で実行する。
console/seed_data/default_ai_models.json のモデルを、ai_modelsテーブルが空のときだけ登録する。

- 1件でもモデルがあれば何もしない（管理者が編集・削除したモデルを、起動のたびに
  復活・上書きしない。別の環境からデータを取り込んだ場合とも衝突しない）。
- 環境変数 SEED_AI_MODELS=0 で無効にできる（既定は有効）。
- 登録したモデルは、.env に各プロバイダーのAPIキー（OPENAI_API_KEY / ANTHROPIC_API_KEY /
  GOOGLE_API_KEY）を設定すれば使える。一覧を更新するときはJSONファイルを編集する
  （マイグレーションは不要）。
"""

import json
import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from console.models import AIModel

SEED_FILE = Path(__file__).resolve().parents[2] / 'seed_data' / 'default_ai_models.json'
ENV_ENABLED = 'SEED_AI_MODELS'

_FIELDS = (
    'name', 'enabled', 'sort_order', 'ai_model_type', 'ai_model_class', 'ai_model_name',
    'options', 'consumption_credits', 'dimensions', 'support_image', 'support_pdf',
    'consumption_credits_ft', 'input_token_price', 'output_token_price', 'memo', 'model_card_url',
)


class Command(BaseCommand):
    help = 'ai_modelsが空のとき、console/seed_data/default_ai_models.json の初期AIモデルを登録する'

    def handle(self, *args, **options):
        if os.environ.get(ENV_ENABLED, '1').strip() == '0':
            self.stdout.write(f'seed_ai_models: {ENV_ENABLED}=0; skipped.')
            return
        existing = AIModel.objects.count()
        if existing:
            self.stdout.write(f'seed_ai_models: ai_models already has {existing} row(s); skipped.')
            return

        try:
            models = json.loads(SEED_FILE.read_text(encoding='utf-8'))['models']
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(f'seed_ai_models: failed to read {SEED_FILE}: {exc}')

        valid_types = {choice for choice, _ in AIModel.MODEL_TYPE_CHOICES}
        valid_classes = {choice for choice, _ in AIModel.MODEL_CLASS_CHOICES}
        objs = []
        for entry in models:
            unknown = set(entry) - set(_FIELDS)
            if unknown:
                raise CommandError(f'seed_ai_models: unknown field(s) {sorted(unknown)} in {entry.get("name")!r}')
            if entry.get('ai_model_type') not in valid_types or entry.get('ai_model_class') not in valid_classes:
                raise CommandError(f'seed_ai_models: invalid type/class in {entry.get("name")!r}')
            objs.append(AIModel(**entry))

        with transaction.atomic():
            AIModel.objects.bulk_create(objs)
        counts = {t: sum(1 for o in objs if o.ai_model_type == t) for t in sorted(valid_types)}
        self.stdout.write(self.style.SUCCESS(f'seed_ai_models: created {len(objs)} AI model(s) {counts}.'))
