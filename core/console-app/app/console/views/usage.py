import os
from django.http import JsonResponse
from django.shortcuts import render
from django.core.exceptions import PermissionDenied, ValidationError
from django.views.decorators.csrf import csrf_exempt
from django.utils.safestring import mark_safe
import numpy as np
import pytz
import calendar
import json
from accounts.utils import *
from ..models import *
from ..utils import *
from ..charge_utils import *

def index(request, identifier=None):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    group = get_current_group(request)
    if identifier:
        prompts = Prompt.objects.filter(group=group, identifier=identifier).all()
    else:
        prompts = Prompt.objects.filter(group=group).all()
    if prompts is None:
        raise PermissionDenied

    (start_date, end_date) = get_date_term(request)
    usage_data = get_usage(start_date=start_date, end_date=end_date, group=group, identifier=identifier)

    data = []
    for key in usage_data['date_counts'].keys():
        data.append(usage_data['date_counts'][key])
    y_max = np.max(data) * 1.2

    model_usage_data = []
    for key in usage_data['model_usages'].keys():
        model_usage_data.append(usage_data['model_usages'][key])
        
    return render(request, 'console/usage_index.html', {
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat(),
        'prompts': Prompt.get_dict(get_assigned_groups(request)),
        'ai_models': AIModel.get_dict(),
        'knowledge_stores': KnowledgeStore.get_dict(get_assigned_groups(request)),
        'mode': 'prompt' if identifier else 'all',
        'prompts': prompts,
        'labels': mark_safe(json.dumps(usage_data['date_labels'])),
        'data': mark_safe(json.dumps(data)),
        'y_max': y_max,
        'total_count': usage_data['total_count'],
        'total_input_tokens': usage_data['total_input_tokens'],
        'total_output_tokens': usage_data['total_output_tokens'],
        'total_consumption_credits': usage_data['total_consumption_credits'],
        'total_consumption_units': usage_data['total_consumption_units'],
        'model_usages_data': model_usage_data,
    })

@csrf_exempt
def usage_json(request):
    require_management_api_key(request)
    payload = json.loads(request.body)
    group_id = payload.get('group_id', None)
    if group_id is None:
        raise ValidationError
    group = Group.objects.get(pk=group_id)
    if group is None:
        raise ValidationError
    start_timestamp = payload.get('start_timestamp', None)
    end_timestamp = payload.get('end_timestamp', None)
    if start_timestamp is not None and end_timestamp is not None:
        start_date = datetime.datetime.fromtimestamp(start_timestamp, pytz.utc)
        end_date = datetime.datetime.fromtimestamp(end_timestamp, pytz.utc)
    else:
        jst = pytz.timezone('Asia/Tokyo')
        now = datetime.datetime.now(jst)
        start_date = datetime.datetime(now.year, now.month, 1, 0, 0, 0, 0, jst)
        end_date = datetime.datetime(now.year, now.month, calendar.monthrange(now.year, now.month)[1], 23, 59, 59, 999, jst)
    usages = get_usage(start_date, end_date, group)
    return JsonResponse(usages)
