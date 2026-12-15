"""初回起動時に管理者ユーザー `admin` を作る管理コマンド。

Docker Composeの起動時（console-migrateサービス）に、マイグレーションの後で実行する。

    ADMIN_PASSWORD  adminのパスワード（設定されている場合だけ作る）
    ADMIN_EMAIL     adminのメールアドレス（任意。設定すると確認済みとして登録する）

- `admin` がすでにいれば何もしない。パスワードも上書きしない（.envの値を後から変えても
  反映されない。変える場合はコンソールの画面か `manage.py changepassword admin` で行う）。
- `ADMIN_PASSWORD` が未設定なら作らずに警告を出す。
- パスワードはDjangoのパスワード検証（AUTH_PASSWORD_VALIDATORS）にかけ、通らなければエラーにする。
- `admin` はスーパーユーザーとして作る。SaaS機能（SAAS_FEATURES_ENABLED=1）では、
  所有者のユーザー名が `admin` のグループがSaaS運営者になる（saas/utils.py: is_saas_admin）。
- ユーザーを作ると、console/signals.pyにより専用のグループ・プロフィール・設定が自動で作られる。
- メール確認を必須（ACCOUNT_EMAIL_VERIFICATION=mandatory）にしている環境では、
  ADMIN_EMAILを設定しないとadminでログインできない。
"""

import os

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

ADMIN_USERNAME = 'admin'


class Command(BaseCommand):
    help = 'ADMIN_PASSWORD（とADMIN_EMAIL）から管理者ユーザー admin を作成する（すでにいれば何もしない）'

    def handle(self, *args, **options):
        if User.objects.filter(username=ADMIN_USERNAME).exists():
            self.stdout.write(f'ensure_admin_user: user {ADMIN_USERNAME!r} already exists; skipped.')
            return

        password = os.environ.get('ADMIN_PASSWORD', '')
        email = os.environ.get('ADMIN_EMAIL', '').strip()
        if not password:
            self.stdout.write(self.style.WARNING(
                f'ensure_admin_user: ADMIN_PASSWORD is not set; user {ADMIN_USERNAME!r} was not created.'
            ))
            return
        try:
            validate_password(password, user=User(username=ADMIN_USERNAME, email=email))
        except ValidationError as exc:
            raise CommandError('ensure_admin_user: ADMIN_PASSWORD is too weak: ' + ' '.join(exc.messages))
        if email and User.objects.filter(email__iexact=email).exists():
            raise CommandError(f'ensure_admin_user: ADMIN_EMAIL {email!r} is already used by another user.')

        from allauth.account.models import EmailAddress

        with transaction.atomic():
            user = User.objects.create_superuser(username=ADMIN_USERNAME, email=email, password=password)
            if email:
                EmailAddress.objects.update_or_create(
                    user=user,
                    email=email,
                    defaults={'verified': True, 'primary': True},
                )
        self.stdout.write(self.style.SUCCESS(
            f'ensure_admin_user: created user {ADMIN_USERNAME!r}' + (f' <{email}>' if email else '') + '.'
        ))
