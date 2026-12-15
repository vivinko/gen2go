from django.conf import settings


def is_saas_admin(group_profile):
    """SaaS運営者かどうかを判定する唯一の基準。

    所有者のユーザー名が`admin`のグループを運営者とする。`SAAS_FEATURES_ENABLED`の
    チェックもここで行うため、呼び出し側でフラグを確認する必要はない。
    """
    if not settings.SAAS_FEATURES_ENABLED:
        return False
    return bool(group_profile and group_profile.owner_user and group_profile.owner_user.username == 'admin')
