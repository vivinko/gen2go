"""console/signals.pyのcreate_group()から呼ばれる、SaaS運営専用のreseller紐付けロジック。

SAAS_FEATURES_ENABLED=0のときはconsole/signals.py側でこの関数自体を呼ばないため、
resellerは常にNoneのまま（reseller未設定のグループ作成と同じ挙動）になる。
"""

from saas.middleware import SignupResellerCodeMiddleware


def resolve_reseller_from_request(request):
    """署名申込URLのreseller_codeから対応するResellerを解決し、セッションの一時値を消費する。

    Returns:
        Reseller または None（コードが無い/該当するResellerが無い場合）。
    """
    from console.models import Reseller

    if not request:
        return None
    session_key = SignupResellerCodeMiddleware.SESSION_KEY
    code_from_session = None
    if hasattr(request, 'session'):
        if session_key in request.session:
            code_from_session = request.session[session_key]
    code = code_from_session or SignupResellerCodeMiddleware._extract_code_from_query(request)
    reseller = None
    if code:
        reseller = Reseller.objects.filter(code=code).first()
    if hasattr(request, 'session') and code_from_session is not None:
        # Clear the one-time code after using it so it cannot leak into another signup flow.
        request.session.pop(session_key, None)
    return reseller
