from django.utils.deprecation import MiddlewareMixin
from django.shortcuts import render
from console.exceptions import *

class AppExceptionMiddleware(MiddlewareMixin):
    def process_exception(self, request, e):
        if isinstance(e, AppException):
            return render(request, 'core/app_exception.html', {'message': str(e)}, status=500)
        return None
