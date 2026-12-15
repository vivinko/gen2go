import logging
import threading

_thread_locals = threading.local()

def get_current_request():
    return getattr(_thread_locals, 'request', None)

class RequestMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.logger = logging.getLogger('django.request')

    def __call__(self, request):
        self.logger.debug(f'Request: {request.method} {request.get_full_path()}')
        _thread_locals.request = request
        response = self.get_response(request)
        self.logger.debug(f'Response: {response.status_code} {response.reason_phrase}')
        return response
