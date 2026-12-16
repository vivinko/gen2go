from django.conf import settings
from django.http import Http404
from django.shortcuts import render
from ..models import *

def model_consumption_credits(request):
    if not settings.SAAS_FEATURES_ENABLED:
        raise Http404
    if not request.user.is_superuser:
        llms = AIModel.objects.filter(enabled=True, ai_model_type__in=('LLM', 'IMAGE',)).order_by('sort_order', 'name').all()
    else:
        llms = AIModel.objects.filter(ai_model_type__in=('LLM', 'IMAGE',)).order_by('sort_order', 'name').all()
    return render(request, 'console/pages/model_consumption_credits.html', {
        'llms': llms,
        'is_superuser': request.user.is_superuser,
    })
