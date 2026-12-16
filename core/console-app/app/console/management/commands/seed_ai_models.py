"""初期AIモデルを登録する管理コマンド。

Docker Composeの起動時（console-migrateサービス）に、マイグレーションの後で実行する。
console/seed_data/default_ai_models.json のモデルを、ai_modelsテーブルが空のときだけ、
idを保ったまま登録する（形式とidの扱いは console/ai_model_transfer.py を参照）。

- 1件でもモデルがあれば何もしない（管理者が編集・削除したモデルを、起動のたびに
  復活・上書きしない）。既にある環境へモデルを追加するときは import_ai_models を使う。
- 環境変数 SEED_AI_MODELS=0 で無効にできる（既定は有効）。
- 登録したモデルは、.env に各プロバイダーのAPIキー（OPENAI_API_KEY / ANTHROPIC_API_KEY /
  GOOGLE_API_KEY）を設定すれば使える。
"""

import os
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from console import ai_model_transfer
from console.models import AIModel

SEED_FILE = Path(__file__).resolve().parents[2] / 'seed_data' / 'default_ai_models.json'
ENV_ENABLED = 'SEED_AI_MODELS'


class Command(BaseCommand):
    help = 'ai_modelsが空のとき、console/seed_data/default_ai_models.json の初期AIモデルをidを保って登録する'

    def handle(self, *args, **options):
        if os.environ.get(ENV_ENABLED, '1').strip() == '0':
            self.stdout.write(f'seed_ai_models: {ENV_ENABLED}=0; skipped.')
            return
        existing = AIModel.objects.count()
        if existing:
            self.stdout.write(f'seed_ai_models: ai_models already has {existing} row(s); skipped.')
            return

        try:
            records = ai_model_transfer.load_file(SEED_FILE)
            plan = ai_model_transfer.plan_import(records)
            ai_model_transfer.apply_plan(plan)
        except ai_model_transfer.TransferError as exc:
            raise CommandError(f'seed_ai_models: {exc}')

        created = [change.record for change in plan.creates]
        enabled = sum(1 for record in created if record.get('enabled', True))
        self.stdout.write(self.style.SUCCESS(
            f'seed_ai_models: created {len(created)} AI model(s) ({enabled} enabled).'
        ))
