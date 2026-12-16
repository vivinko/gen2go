"""LiteLLMのモデル一覧を参照して、AIモデルを探す・追加する・点検する管理コマンド。

    python manage.py litellm_models list [--provider anthropic] [--type llm] [--search opus] [--all]
    python manage.py litellm_models add claude-opus-5-5 gemini/gemini-3-flash-preview [--name 表示名] [--disabled] [--dry-run]
    python manage.py litellm_models check [--all]

- list: Gen2Goで使えて、まだ登録していないモデルを表示する（--all で登録済み・提供終了も表示）。
- add: 一覧のキー（list の左端）を指定して追加する。価格・対応機能・オプションは一覧から作る。
  追加したモデルのidは200から振られる。
- check: 登録済みのモデルについて、提供終了（予定）・後継モデル・価格の変更を表示する。

一覧は既定でGitHubから読む。--url で別のURL、--file でローカルのファイルを指定できる
（インターネットに出られない環境では、ファイルを持ち込んで --file を使う）。
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from console import litellm_catalog
from console.ai_model_options import validate_options
from console.models import AIModel

PROVIDER_CHOICES = sorted(litellm_catalog.PROVIDERS)
TYPE_CHOICES = {'llm': 'LLM', 'embedding': 'EMBEDDING', 'image': 'IMAGE'}


def _price(value):
    return '-' if value is None else f'{value:g}'


class Command(BaseCommand):
    help = 'LiteLLMのモデル一覧から、AIモデルを探す（list）・追加する（add）・点検する（check）'

    def add_arguments(self, parser):
        subparsers = parser.add_subparsers(dest='action', required=True)

        def common(sub):
            sub.add_argument('--url', help=f'一覧のURL（既定: {litellm_catalog.DEFAULT_URL}）')
            sub.add_argument('--file', help='ローカルの一覧のファイル（指定するとURLから読まない）')

        list_parser = subparsers.add_parser('list', help='追加できるモデルを表示する')
        common(list_parser)
        list_parser.add_argument('--provider', choices=PROVIDER_CHOICES, help='プロバイダーで絞り込む')
        list_parser.add_argument('--type', choices=sorted(TYPE_CHOICES), help='モデルタイプで絞り込む')
        list_parser.add_argument('--search', help='キーに含まれる文字列で絞り込む')
        list_parser.add_argument('--all', action='store_true', help='登録済み・提供終了のモデルも表示する')

        add_parser = subparsers.add_parser('add', help='モデルを追加する')
        common(add_parser)
        add_parser.add_argument('keys', nargs='+', help='一覧のキー（list の左端の値）')
        add_parser.add_argument('--name', help='表示名（モデルを1つだけ指定したとき。省略するとモデル名）')
        add_parser.add_argument('--sort-order', type=int, default=100, help='表示順（既定: 100）')
        add_parser.add_argument('--disabled', action='store_true', help='無効の状態で追加する')
        add_parser.add_argument('--dry-run', action='store_true', help='表示するだけで、データベースを変えない')

        check_parser = subparsers.add_parser('check', help='登録済みのモデルを点検する')
        common(check_parser)
        check_parser.add_argument('--all', action='store_true', help='無効のモデルも点検する')

    def handle(self, *args, **options):
        try:
            data = litellm_catalog.load(url=options.get('url'), file=options.get('file'))
        except litellm_catalog.CatalogError as exc:
            raise CommandError(str(exc))
        models = litellm_catalog.catalog_models(data)
        getattr(self, f'_{options["action"]}')(models, options)

    # ------------------------------------------------------------------
    def _list(self, models, options):
        today = date.today()
        registered = set(AIModel.objects.values_list('ai_model_class', 'ai_model_name'))
        provider_class = litellm_catalog.PROVIDERS[options['provider']][0] if options['provider'] else None
        model_type = TYPE_CHOICES.get(options['type']) if options['type'] else None
        shown = 0
        for model in models:
            if provider_class and model.ai_model_class != provider_class:
                continue
            if model_type and model.ai_model_type != model_type:
                continue
            if options['search'] and options['search'].lower() not in model.key.lower():
                continue
            is_registered = (model.ai_model_class, model.ai_model_name) in registered
            if not options['all'] and (is_registered or model.is_retired(today)):
                continue
            notes = []
            if is_registered:
                notes.append('登録済み')
            if model.deprecation_date:
                label = '提供終了' if model.is_retired(today) else '提供終了予定'
                notes.append(f'{label} {model.deprecation_date.isoformat()}')
            self.stdout.write(
                f'{model.key:50} {model.ai_model_type:9} '
                f'入力 {_price(model.input_price):>8} / 出力 {_price(model.output_price):>8} '
                f'{litellm_catalog.capabilities(model):24} {" ".join(notes)}'
            )
            shown += 1
        self.stdout.write(f'{shown} 件（価格は100万トークンあたりのドル）')

    # ------------------------------------------------------------------
    def _add(self, models, options):
        if options['name'] and len(options['keys']) > 1:
            raise CommandError('--name は、モデルを1つだけ指定したときに使えます。')
        by_key = {model.key: model for model in models}
        today = date.today()
        records = []
        for key in options['keys']:
            model = by_key.get(key)
            if model is None:
                raise CommandError(f'{key}: Gen2Goで使えるモデルとして一覧にありません（list で確かめてください）。')
            existing = AIModel.objects.filter(
                ai_model_class=model.ai_model_class, ai_model_name=model.ai_model_name
            ).first()
            if existing:
                self.stdout.write(f'スキップ: {key} は登録済みです（id {existing.id}）。')
                continue
            if model.is_retired(today):
                self.stdout.write(self.style.WARNING(
                    f'注意: {key} は提供終了日（{model.deprecation_date.isoformat()}）を過ぎています。'
                ))
            record = litellm_catalog.build_record(
                model, name=options['name'], enabled=not options['disabled'],
                sort_order=options['sort_order'], today=today,
            )
            problems = validate_options(record['options'])
            if problems:
                raise CommandError(f'{key}: 作ったオプションに問題があります: {problems}')
            records.append(record)
            self.stdout.write(
                f'追加: {record["name"]} ({record["ai_model_type"]}, {record["ai_model_class"]}/{record["ai_model_name"]})'
                f'{"" if record["enabled"] else "（無効）"}'
            )
            if record['options']:
                self.stdout.write(f'    options: {record["options"]}')
            self.stdout.write(
                f'    価格: 入力 {record["input_token_price"]:g} / 出力 {record["output_token_price"]:g}、'
                f'画像: {record["support_image"]}、PDF: {record["support_pdf"]}'
                + (f'、次元数: {record["dimensions"]}' if record['dimensions'] else '')
            )
        if not records:
            return
        if options['dry_run']:
            self.stdout.write('--dry-run のため、データベースは変えていません。')
            return
        with transaction.atomic():
            created = [AIModel.objects.create(**record) for record in records]
        ids = ', '.join(str(model.id) for model in created)
        self.stdout.write(self.style.SUCCESS(
            f'{len(created)} 件を追加しました（id: {ids}）。表示名・表示順・消費クレジットは管理画面で調整できます。'
        ))

    # ------------------------------------------------------------------
    def _check(self, models, options):
        today = date.today()
        queryset = AIModel.objects.order_by('id')
        if not options['all']:
            queryset = queryset.filter(enabled=True)
        problems = 0
        for ai_model in queryset:
            if ai_model.ai_model_class not in litellm_catalog.CLASS_PREFIXES:
                continue
            label = f'id {ai_model.id} {ai_model.name} ({ai_model.ai_model_class}/{ai_model.ai_model_name})'
            model = litellm_catalog.find(models, ai_model.ai_model_class, ai_model.ai_model_name)
            if model is None:
                self.stdout.write(f'{label}: LiteLLMの一覧にありません（提供終了しているか、名前が違う可能性があります）')
                problems += 1
                continue
            notes = []
            if model.deprecation_date:
                successor = model.entry.get('successor_model')
                state = '提供終了' if model.is_retired(today) else '提供終了予定'
                notes.append(f'{state} {model.deprecation_date.isoformat()}' + (f'（後継: {successor}）' if successor else ''))
            for field, value in (('input_token_price', model.input_price), ('output_token_price', model.output_price)):
                current = getattr(ai_model, field)
                # 0は価格を設定していないものとみなす
                if value is not None and current and abs(current - value) > 1e-9:
                    notes.append(f'{field}: {current:g} -> {value:g}')
            if notes:
                problems += 1
                writer = self.style.ERROR if model.is_retired(today) else self.style.WARNING
                self.stdout.write(writer(f'{label}: ' + '、'.join(notes)))
        self.stdout.write(f'点検したモデルのうち {problems} 件に注意点があります。')
