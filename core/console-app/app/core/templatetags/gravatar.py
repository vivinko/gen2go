from django import template
import hashlib
from urllib.parse import urlencode
import os

register = template.Library()


@register.filter(name='gravatar')
def gravatar(user):
    # 既定では外部サービス（Gravatar）へメールアドレスのハッシュを送らず、
    # 同梱の画像を使う。GRAVATAR_ENABLED=1のときだけGravatarを使う。
    if os.environ.get('GRAVATAR_ENABLED', '0') != '1':
        from django.contrib.staticfiles.storage import staticfiles_storage
        return staticfiles_storage.url('core/img/avatar.svg')

    email = user.email.lower().encode('utf-8')
    default = 'mm'
    size = 256
    url = 'https://www.gravatar.com/avatar/{md5}?{params}'.format(
        md5=hashlib.md5(email).hexdigest(),
        params=urlencode({'d': default, 's': str(size)})
    )
    return url

