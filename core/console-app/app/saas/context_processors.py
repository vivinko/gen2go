from django.conf import settings


def saas_features(request):
    """テンプレート側で課金・運営者管理画面へのリンクを出し分けるためのフラグを供給する。"""
    return {
        'SAAS_FEATURES_ENABLED': settings.SAAS_FEATURES_ENABLED,
    }
