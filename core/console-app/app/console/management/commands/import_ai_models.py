"""AIモデルをファイルから取り込む管理コマンド。

    python manage.py import_ai_models FILE [--dry-run] [--update]

- FILE は export_ai_models で書き出したJSON、またはDjangoの dumpdata の形式。
- idを保って取り込む。取り込み先にないidのモデルは追加する。
- 同じidで同じモデル（モデルクラスとモデル名が一致）は、差分を表示するだけで変えない。
  --update を付けると、ファイルの値で上書きする。
- 同じidで別のモデルがあれば、衝突として何も取り込まない。
- --dry-run では、何が起きるかを表示するだけでデータベースを変えない。
"""

from django.core.management.base import BaseCommand, CommandError

from console import ai_model_transfer


def _short(value, limit=60):
    text = repr(value)
    return text if len(text) <= limit else text[:limit - 3] + '...'


class Command(BaseCommand):
    help = 'AIモデルをファイルから取り込む（idを保つ）'

    def add_arguments(self, parser):
        parser.add_argument('file', help='export_ai_models で書き出したJSON、または dumpdata の形式のJSON')
        parser.add_argument('--dry-run', action='store_true', help='表示するだけで、データベースを変えない')
        parser.add_argument('--update', action='store_true', help='同じモデルの差分をファイルの値で上書きする')

    def handle(self, *args, **options):
        try:
            records = ai_model_transfer.load_file(options['file'])
            plan = ai_model_transfer.plan_import(records, update=options['update'])
        except ai_model_transfer.TransferError as exc:
            raise CommandError(str(exc))

        self._report(plan, options['update'])
        if plan.conflicts:
            raise CommandError(f'{len(plan.conflicts)} 件の衝突があるため、何も取り込みませんでした。')
        if options['dry_run']:
            self.stdout.write('--dry-run のため、データベースは変えていません。')
            return
        try:
            ai_model_transfer.apply_plan(plan)
        except ai_model_transfer.TransferError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(
            f'取り込みました: 追加 {len(plan.creates)} 件、更新 {len(plan.updates)} 件。'
        ))

    def _report(self, plan, update):
        for change in plan.creates:
            record = change.record
            model_id = record.get('id') or '(新しいid)'
            state = '' if record.get('enabled', True) else '（無効）'
            self.stdout.write(f'追加: id {model_id} {record["name"]}{state}')
        for title, changes in (('更新', plan.updates), ('差分あり（--update で上書き）', plan.differs)):
            for change in changes:
                self.stdout.write(f'{title}: id {change.target.id} {change.target.name}')
                for name, (current, new) in change.diff.items():
                    self.stdout.write(f'    {name}: {_short(current)} -> {_short(new)}')
        for message in plan.warnings:
            self.stdout.write(self.style.WARNING(f'注意: {message}'))
        for message in plan.conflicts:
            self.stdout.write(self.style.ERROR(f'衝突: {message}'))
        self.stdout.write(
            f'追加 {len(plan.creates)} / 更新 {len(plan.updates)} / 差分あり {len(plan.differs)} / '
            f'変更なし {len(plan.unchanged)} / 衝突 {len(plan.conflicts)}'
        )
