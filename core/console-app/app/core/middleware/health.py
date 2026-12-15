from django.utils.deprecation import MiddlewareMixin
from django.http import HttpResponse

class HealthCheckMiddleware(MiddlewareMixin):
    def process_request(self, request):
        if request.META['PATH_INFO'] == '/health':
            return HttpResponse('OK')