import json
import os
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.core.exceptions import PermissionDenied
from django.views.decorators.csrf import csrf_exempt
from guardian.core import ObjectPermissionChecker as checker
import csv
import calendar
from accounts.utils import *
from console.utils import require_management_api_key
from ..models import *
from ..charge_utils import *
from core.generation_log_store import get_generation_log_store

def index(request, identifier=None):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    if identifier:
        prompts = Prompt.objects.filter(group__in=get_assigned_groups(request), identifier=identifier).all()
    else:
        prompts = Prompt.objects.filter(group=get_current_group(request)).all()
    if prompts is None:
        raise PermissionDenied

    (start_date, end_date) = get_date_term(request)
    items = get_generation_logs(start_date, end_date, get_current_group(request), identifier, mode='simple')

    return render(request, 'console/log_index.html', {
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat(),
        'object_list': items,
        'prompt_names': Prompt.get_dict(get_assigned_groups(request)),
        'ai_model_names': AIModel.get_dict(),
        'knowledge_store_names': KnowledgeStore.get_dict(get_assigned_groups(request)),
        'mode': 'prompt' if identifier else 'all',
        'prompts': prompts,
    })

def download(request, identifier=None):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    
    if identifier:
        prompts = Prompt.objects.filter(group__in=get_assigned_groups(request), identifier=identifier).all()
        prompt_names = Prompt.get_dict(get_assigned_groups(request))
    else:
        prompts = Prompt.objects.filter(group=get_current_group(request)).all()
        prompt_names = Prompt.get_dict([get_current_group(request)])
    if prompts is None:
        raise PermissionDenied

    ai_model_names = AIModel.get_dict()
    knowledge_store_names = KnowledgeStore.get_dict(get_assigned_groups(request))
    search_engine_names = SearchEngine.get_dict()
    group_user_keys = get_group_user_keys(request)

    (start_date, end_date) = get_date_term(request)
    items = get_generation_logs(start_date, end_date, get_current_group(request), identifier, mode='all')
    response = HttpResponse(
        content_type='text/csv',
        headers={'Content-Disposition': 'attachment; filename="gen2go_generation_log.csv"'}
    )
    writer = csv.writer(response, quoting=csv.QUOTE_ALL)
    writer.writerow([
        'prompt_identifier',
        'prompt_name',
        'generated_at',
        'generated_user',
        'status',
        'generation_time',
        'total_generation_time',
        'system_message',
        'human_message',
        'input_image_size',
        'input_tokens',
        'ai_message',
        'output_tokens',
        'ai_model_name',
        'max_tokens',
        'temperature',
        'knowledge_store_name',
        'search_engine_name',
        'model_api_key_mode',
        'save_content',
        'session_id',
    ])
    for item in items:
        writer.writerow([
            item['prompt_identifier'],
            prompt_names.get(item['prompt_identifier'], item['prompt_identifier']),
            item['generated_at'],
            group_user_keys.get(item.get('user_key', ''), ''),
            item['status'],
            item['generation_time'],
            item['total_generation_time'],
            item['system_message'],
            ''.join(item['human_message']),
            item['input_image_size'] if 'input_image_size' in item else '',
            item['input_tokens'],
            ''.join(item['ai_message']),
            item['output_tokens'],
            ai_model_names[item['use_model_id']],
            item['max_tokens'],
            item['temperature'],
            knowledge_store_names[item['knowledge_store_identifier']] if item['knowledge_store_identifier'] in knowledge_store_names else '',
            search_engine_names[item['search_engine_id']] if 'search_engine_id' in item and item['search_engine_id'] is not None else '',
            item['model_api_key_mode'],
            item['save_content'],
            item['session_id'] if 'session_id' in item else '',
        ])
    return response

def detail(request, identifier, generated_at):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    store = get_generation_log_store()
    log = store.get_item(str(identifier), generated_at)
    if log is None:
        raise FileNotFoundError
    group_ids = []
    for group in get_assigned_groups(request):
        group_ids.append(group.pk)
    if log['group_id'] not in group_ids:
        prompt = Prompt.objects.filter(identifier=log['prompt_identifier']).first()
        if prompt is None:
            return PermissionDenied
        elif not checker(request.user).has_perm('console.view_prompt', prompt):
            return PermissionDenied
    group_user_keys = get_group_user_keys(request)
    tool_logs = []
    if 'tool_requests' in log and log['tool_requests']:
        for i in range(0, len(log['tool_requests'])):
            title = log['tool_requests'][i]['name']
            if title == 'KnowledgeStoreTool':
                tool_args = json.loads(log['tool_requests'][i]['arguments'])
                if type(tool_args) == str:
                    tool_args = json.loads(tool_args)
                title = '%s - %s' % (title, tool_args['message'],)
            content = log['tool_responses'][i]['content']
            if log['tool_requests'][i]['name'] != 'KnowledgeStoreTool':
                tool_args = json.loads(log['tool_requests'][i]['arguments'])
                if type(tool_args) == str:
                    tool_args = json.loads(tool_args)
                content = '%s\n===\n%s' % (json.dumps(tool_args, ensure_ascii=False), content,)
            tool_logs.append({
                'title': title,
                'content': content,
            })
    return render(request, 'console/log_detail.html', {
        'log': log,
        'tool_logs': tool_logs,
        'generated_user': group_user_keys.get(log.get('user_key', None), None),
        'prompt_names': Prompt.get_dict(get_assigned_groups(request)),
        'ai_model_names': AIModel.get_dict(),
        'knowledge_store_names': KnowledgeStore.get_dict(get_assigned_groups(request)),
        'consumption_credits': get_consumption_credits(log)
    })

def chat_index(request, identifier):
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied

    (start_date, end_date) = get_date_term(request)
    items = get_chat_logs(start_date, end_date, identifier)
    group_user_keys = get_group_user_keys(request)
    for i in range(0, len(items)):
        items[i]['messages'].reverse()
        human_messages = []
        for message in items[i]['messages']:
            if message['role'] == 'user':
                segments = message.get('message')
                if isinstance(segments, str):
                    rendered_message = segments
                elif isinstance(segments, (list, tuple)):
                    rendered_message = ''.join(str(part) for part in segments if part is not None)
                elif segments is None:
                    rendered_message = ''
                else:
                    rendered_message = str(segments)
                if rendered_message:
                    human_messages.append(rendered_message)
        if items[i]['system_params']:
            description_values = [
                str(value) for value in items[i]['system_params'].values() if value not in (None, '')
            ]
            if description_values:
                items[i]['description'] = ','.join(description_values)
                continue
        # Fallback to human message summary when system params are absent or empty.
        description = ','.join(human_messages)
        items[i]['description'] = description if len(description) < 80 else description[:80] + '...'
        generated_user = group_user_keys.get(items[i].get('user_key', None), None)
        items[i]['generated_user_name'] = "%s %s" % (generated_user.last_name, generated_user.first_name) if generated_user else '（公開チャット）'
    request.session['chat_logs'] = items

    return render(request, 'console/chat_log_index.html', {
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat(),
        'object_list': items,
        'prompt': prompt,
    })

def chat_detail(request, identifier, session_id):
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    if 'chat_logs' not in request.session:
        raise FileNotFoundError
    items = request.session['chat_logs']
    log = None
    for item in items:
        if item['session_id'] == str(session_id):
            log = item
            break
    if log is None:
        raise FileNotFoundError
    for i in range(0, len(log['messages'])):
        try:
            data = json.loads(log['messages'][i]['message'][0])
            log['messages'][i]['message'] = data['answer']
        except json.JSONDecodeError:
            lines = log['messages'][i]['message'][0].split('\n')
            try:
                line_data = []
                for line in lines:
                    data = json.loads(line)
                    line_data.append(data['answer'])
                log['messages'][i]['message'] = '\n\n'.join(line_data)
            except json.JSONDecodeError:
                log['messages'][i]['message'] = '\n'.join(log['messages'][i]['message'])
    return render(request, 'console/chat_log_detail.html', {
        'log': log,
        'prompt': prompt,
    })

@csrf_exempt
def logs_json(request):
    require_management_api_key(request)
    payload = json.loads(request.body)
    identifier = payload.get('identifier', None)
    if identifier is None:
        raise ValidationError
    start_timestamp = payload.get('start_timestamp', None)
    end_timestamp = payload.get('end_timestamp', None)
    if start_timestamp is not None and end_timestamp is not None:
        start_date = datetime.datetime.fromisoformat(start_timestamp)
        end_date = datetime.datetime.fromisoformat(end_timestamp)
    else:
        jst = pytz.timezone('Asia/Tokyo')
        now = datetime.datetime.now(jst)
        start_date = datetime.datetime(now.year, now.month, 1, 0, 0, 0, 0, jst)
        end_date = datetime.datetime(now.year, now.month, calendar.monthrange(now.year, now.month)[1], 23, 59, 59, 999, jst)
    logs = get_generation_logs(start_date, end_date, None, identifier, mode='all')
    return JsonResponse({'logs': logs}, json_dumps_params={'ensure_ascii': False})

@csrf_exempt
def chat_logs_json(request):
    require_management_api_key(request)
    payload = json.loads(request.body)
    identifier = payload.get('identifier', None)
    if identifier is None:
        raise ValidationError
    start_timestamp = payload.get('start_timestamp', None)
    end_timestamp = payload.get('end_timestamp', None)
    if start_timestamp is not None and end_timestamp is not None:
        start_date = datetime.datetime.fromisoformat(start_timestamp)
        end_date = datetime.datetime.fromisoformat(end_timestamp)
    else:
        jst = pytz.timezone('Asia/Tokyo')
        now = datetime.datetime.now(jst)
        start_date = datetime.datetime(now.year, now.month, 1, 0, 0, 0, 0, jst)
        end_date = datetime.datetime(now.year, now.month, calendar.monthrange(now.year, now.month)[1], 23, 59, 59, 999, jst)
    logs = get_chat_logs(start_date, end_date, identifier)
    return JsonResponse({'logs': logs}, json_dumps_params={'ensure_ascii': False})
