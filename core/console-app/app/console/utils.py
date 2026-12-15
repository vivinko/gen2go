import datetime
import pytz
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_naive, make_aware
import uuid
import html
from django.utils.safestring import mark_safe
from decimal import Decimal
import logging
from core.generation_log_store import get_generation_log_store
from core.index_job_queue import get_index_job_queue


logger = logging.getLogger('gen2go')


def add_queue(knowledge_store_identifier, source_type, job_id):
    queue = get_index_job_queue()
    queue.enqueue({
        'knowledge_store_identifier': str(knowledge_store_identifier),
        'source_type': source_type,
        'job_id': str(job_id),
    })
    return True

def get_date_term(request):
    jst = pytz.timezone('Asia/Tokyo')

    start_date = request.session.get('start_date', None)
    end_date = request.session.get('end_date', None)
    if start_date is not None and end_date is not None:
        start_date = jst.localize(datetime.datetime.strptime(start_date, '%Y-%m-%d'))
        end_date = jst.localize(datetime.datetime.strptime(end_date, '%Y-%m-%d'))
    else:
        end_date = datetime.datetime.now(jst)
        start_date = end_date - datetime.timedelta(days=6)

    start_date_str = request.GET.get('start_date', None)
    end_date_str = request.GET.get('end_date', None)
    if start_date_str is not None and end_date_str is not None:
        start_date = jst.localize(datetime.datetime.strptime(start_date_str, '%Y-%m-%d'))
        end_date = jst.localize(datetime.datetime.strptime(end_date_str, '%Y-%m-%d'))

    start_date = start_date.replace(hour=0, minute=0, second=0, microsecond=0)
    end_date = end_date.replace(hour=23, minute=59, second=59, microsecond=999999)

    request.session['start_date'] = start_date.strftime('%Y-%m-%d')
    request.session['end_date'] = end_date.strftime('%Y-%m-%d')

    return (start_date, end_date)

def get_date(value):
    dt = parse_datetime(value)
    if is_naive(dt):
        dt = make_aware(dt, pytz.utc)
    jst = pytz.timezone('Asia/Tokyo')
    dt_jst = dt.astimezone(jst)
    return dt_jst.strftime('%Y/%m/%d')

def generate_api_key():
    api_key = str(uuid.uuid4()).replace('-', '')
    api_key += str(uuid.uuid4()).replace('-', '')
    return api_key

def get_generation_logs(start_date, end_date, group, prompt_identifier=None, mode='simple'):
    store = get_generation_log_store()
    start_iso = start_date.astimezone(pytz.utc).isoformat()
    end_iso = end_date.astimezone(pytz.utc).isoformat()
    if prompt_identifier:
        return store.query_by_prompt(prompt_identifier, start_iso, end_iso, mode=mode)
    return store.query_by_group(group.pk, start_iso, end_iso, mode=mode)

def convert_decimal_to_float(obj):
    if isinstance(obj, list):
        return [convert_decimal_to_float(i) for i in obj]
    elif isinstance(obj, dict):
        return {k: convert_decimal_to_float(v) for k, v in obj.items()}
    elif isinstance(obj, Decimal):
        return float(obj)
    return obj

def get_chat_logs(start_date, end_date, prompt_identifier):
    store = get_generation_log_store()
    logs = store.query_by_prompt(
        prompt_identifier,
        start_date.astimezone(pytz.utc).isoformat(),
        end_date.astimezone(pytz.utc).isoformat(),
    )
    results = []
    human_messages = []
    for log in logs:
        if 'session_id' not in log:
            continue
        idx = None
        for i in range(0, len(results)):
            if log['session_id'] == results[i]['session_id']:
                idx = i
                break
        ai_message = log['ai_message']
        if type(ai_message) is not list:
            ai_message = [ai_message]
        human_message = log['human_message']
        if type(human_message) is not list:
            human_message = [human_message]
        if idx is None:
            results.append({
                'session_id': log['session_id'],
                'messages': [
                    { 'role': 'ai', 'message': ai_message, 'context': log['context'] if 'context' in log else [] },
                    { 'role': 'user', 'message': human_message },
                ],
                'generated_at': log['generated_at'],
                'user_key': log['user_key'] if 'user_key' in log else None,
                'system_params': log['system_params'] if 'system_params' in log else None,
            })
        else:
            results[idx]['messages'].append({ 'role': 'ai', 'message': ai_message, 'context': log['context'] if 'context' in log else [] })
            results[idx]['messages'].append({ 'role': 'user', 'message': human_message })
    return convert_decimal_to_float(results)

def str_shorten(value, length):
    html_escape_table = {
        '&': '&amp;',
        '"': '&quot;',
        "'": '&apos;',
        '>': '&gt;',
        '<': '&lt;',
    }
    value = value.replace('\n', '').replace('\r', '').replace('\'', '').replace('"', '')
    value = html.escape(value)
    if len(value) < length:
        value = mark_safe('%s' % value)
    else:
        value = mark_safe('%s...' % value[0:length])
    return "".join(html_escape_table.get(c,c) for c in value)


def require_management_api_key(request):
    """api → console-appの管理API（/api/*.json）の認証。

    MANAGEMENT_API_KEYが未設定か短すぎる場合は、管理APIを無効にする（常に403）。
    """
    import hmac
    from django.conf import settings
    from django.core.exceptions import PermissionDenied

    expected = settings.MANAGEMENT_API_KEY
    supplied = request.headers.get('x-api-key') or ''
    if len(expected) < 32 or not hmac.compare_digest(supplied.encode(), expected.encode()):
        raise PermissionDenied
