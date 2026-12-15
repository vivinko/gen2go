"""ブランド・運営者情報（redplum/settings.py）をテンプレートから参照するタグ。

メール本文（allauth・招待メール）はリクエストなしで描画されるため、context processor
（core.context_processors.AppConsts）の値を使えない。メールのテンプレートではこのタグを使う。
    {% load brand %}{% brand_settings as b %}{{ b.APP_NAME }}
"""
from django import template
from django.conf import settings

register = template.Library()

_KEYS = (
    'APP_NAME', 'CONSOLE_ROOT', 'WEBSITE_URL', 'COMPANY_NAME', 'COMPANY_URL',
)


@register.simple_tag
def brand_settings():
    return {key: getattr(settings, key, '') for key in _KEYS}
