class SignupResellerCodeMiddleware:
    """
    Store reseller codes passed via the signup URL so the POST handler
    can still access them when the group/profile records are created.

    SAAS_FEATURES_ENABLED=1のときだけ
    redplum/settings.py のMIDDLEWAREに追加される（フラグOFF時はこのミドルウェア自体が
    実行されず、console/signals.pyのreseller紐付けも発生しない）。
    """

    SIGNUP_PATH_PREFIX = '/accounts/signup'
    SESSION_KEY = 'signup_reseller_code'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(self.SIGNUP_PATH_PREFIX):
            code = self._extract_code_from_query(request)
            if code:
                # Persist the most recent non-empty code for the session.
                request.session[self.SESSION_KEY] = code
        return self.get_response(request)

    @staticmethod
    def _extract_code_from_query(request):
        """
        Accept both reseller_code and reseller as parameter names to keep the URL flexible.
        """
        code = request.GET.get('reseller_code') or request.GET.get('reseller')
        if code:
            return code.strip()
        return None
