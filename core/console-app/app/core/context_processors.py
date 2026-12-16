import datetime

from django.conf import settings
from django.templatetags.static import static


def AppConsts(request):
    return {
        'APP_NAME': settings.APP_NAME,
        'BRAND_LOGO_URL': settings.BRAND_LOGO_URL or static('core/img/logo.png'),
        'BRAND_FAVICON_URL': settings.BRAND_FAVICON_URL or static('core/img/favicon.ico'),
        'COMPANY_NAME': settings.COMPANY_NAME,
        'COMPANY_URL': settings.COMPANY_URL,
        'WEBSITE_URL': settings.WEBSITE_URL,
        'DOCS_URL': settings.DOCS_URL,
        'STATUS_PAGE_URL': settings.STATUS_PAGE_URL,
        'CONTACT_URL': settings.CONTACT_URL,
        'PRIVACY_POLICY_URL': settings.PRIVACY_POLICY_URL,
        'TERMS_OF_SERVICE_URL': settings.TERMS_OF_SERVICE_URL,
        'KINTONE_PLUGIN_URL': settings.KINTONE_PLUGIN_URL,
        'WORDPRESS_CHAT_PLUGIN_URL': settings.WORDPRESS_CHAT_PLUGIN_URL,
        'CURRENT_YEAR': datetime.date.today().year,
        'CHAT_WIDGET_BASE_URL': settings.CHAT_WIDGET_BASE_URL,
        'API_ROOT': settings.API_ROOT,
        'CONSOLE_ROOT': settings.CONSOLE_ROOT,
        'GEN2GO_JS_URL': settings.GEN2GO_JS_URL,
        'SUPPORT_CHAT_PROMPT_IDENTIFIER': settings.SUPPORT_CHAT_PROMPT_IDENTIFIER,
        'SUPPORT_FORM_ENABLED': settings.SUPPORT_FORM_ENABLED,
    }
