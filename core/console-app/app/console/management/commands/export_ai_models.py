"""AIモデルをファイルに書き出す管理コマンド。

    python manage.py export_ai_models [-o FILE]

書き出したファイルは、別の環境で import_ai_models を使って、idを保ったまま取り込める。
"""

import json

from django.core.management.base import BaseCommand

from console import ai_model_transfer


class Command(BaseCommand):
    help = 'AIモデルをJSONに書き出す（import_ai_models で取り込める形式）'

    def add_arguments(self, parser):
        parser.add_argument('-o', '--output', help='書き出すファイル。省略すると標準出力に書く')

    def handle(self, *args, **options):
        document = ai_model_transfer.export_document()
        text = json.dumps(document, ensure_ascii=False, indent=2) + '\n'
        if options['output']:
            with open(options['output'], 'w', encoding='utf-8') as f:
                f.write(text)
            self.stderr.write(f'{len(document["models"])} 件を {options["output"]} に書き出しました。')
        else:
            self.stdout.write(text, ending='')
