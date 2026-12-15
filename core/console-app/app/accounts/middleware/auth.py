from django.utils.deprecation import MiddlewareMixin
from django.http import HttpResponseRedirect
from urllib.parse import urlencode
from console.models import UserConfig, GroupProfile
from console.views import dashboard

class AuthMiddleware(MiddlewareMixin):
    def process_response(self, request, response):
        exclude_paths = [
            '/accounts/',
            '/accounts_api/',
            '/static/',
            '/api/',
            '/charge_webhook/',
            '/pages/',
            '__debug__',
        ]
        if not request.user.is_authenticated and not any(path in request.path for path in exclude_paths):
            login_url = '/accounts/login'
            query_string = urlencode({'next': request.path})
            return HttpResponseRedirect(f'{login_url}?{query_string}')
        if request.user.is_authenticated and request.host.name == 'apps':
            if request.session.get('current_group', None) is None:
                default_group = UserConfig.objects.filter(user=request.user, config_key='default_group').first()
                if default_group and default_group.config_value != '':
                    profile = GroupProfile.objects.get(pk=int(default_group.config_value))
                    return dashboard.change_current_group(request, profile.owner_user)
        return response
