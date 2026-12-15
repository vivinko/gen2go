from decimal import Decimal
import math
from django.db.models import Count
import datetime
import pytz
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_naive, make_aware
from .models import *
from .utils import *

def get_consumption_credits(item, ai_models = None):
    consumption_credits = calc_comsumption_credits(item, ai_models=ai_models)
    return consumption_credits

def calc_comsumption_credits(item, ai_models = None):
    if 'consumption_credits' in item:
        return Decimal(str(item['consumption_credits']))
    if 'model_api_key_mode' in item:
        if item['model_api_key_mode'] == 'SELF_KEY':
            # TODO: SELF_KEYをカウントするか？
            return Decimal('0.0')
    if ai_models:
        ai_model = ai_models[item['use_model_id']]
    else:
        ai_model = AIModel.objects.get(pk=item['use_model_id'])
    consumption_credits = ai_model.consumption_credits
    if 'custom_model_name' in item and item['custom_model_name'] is not None and item['custom_model_name'] != '':
        consumption_credits = ai_model.consumption_credits_ft
    ratio = Decimal('1.0')
    if item.get('use_image_model', False) is False:
        if 'knowledge_store_identifier' in item and item.get('knowledge_store_identifier', None) is not None:
            ratio = Decimal('2.0')
        elif 'use_examples' in item and item.get('use_examples', False):
            ratio = Decimal('2.0')
        elif 'use_tool' in item and item.get('use_tool', False):
            ratio = Decimal('2.0')
        elif 'session_id' in item and item.get('session_id', None) is not None:
            max_tokens = item.get('max_tokens', None)
            if max_tokens is None or max_tokens > 300:
                ratio = Decimal('2.0')
    if 'input_image_size' in item:
        input_image_size = item.get('input_image_size', None)
        if input_image_size is not None and input_image_size > 0:
            ratio = ratio * Decimal('2.0')
    if 'input_tokens' in item:
        input_tokens = item.get('input_tokens', None)
        if input_tokens is not None:
            ratio = ratio * Decimal(float(math.ceil(input_tokens / 10000)))
    return Decimal(str(consumption_credits)) * ratio

def get_usage(start_date, end_date, group, identifier=None):
    items = get_generation_logs(start_date, end_date, group, identifier)

    labels = []
    current_date = start_date
    while current_date <= end_date:
        labels.append(current_date.strftime('%Y/%m/%d'))
        current_date += datetime.timedelta(days=1)
    date_counts = {}
    for label in labels:
        date_counts[label] = 0
    total_count = 0
    total_input_tokens = 0
    total_output_tokens = 0
    total_consumption_credits = Decimal('0.0')
    model_usages = {}
    ai_models = {}
    for ai_model in AIModel.objects.all():
        ai_models[ai_model.id] = ai_model
    for item in items:
        consumption_credits = get_consumption_credits(item, ai_models=ai_models)
        date_counts[get_date(item['generated_at'])] += 1
        total_count += 1
        total_input_tokens += item['input_tokens'] if item['input_tokens'] is not None else 0
        total_output_tokens += item['output_tokens'] if item['output_tokens'] is not None else 0
        total_consumption_credits += consumption_credits
        
        use_model_id = item['use_model_id']
        model_api_key_mode = item.get('model_api_key_mode', 'HOSTED')
        model_usage_key = '%s_%s' % (use_model_id, model_api_key_mode)
        model_usage = model_usages.get(model_usage_key, {
            'use_model_id': use_model_id,
            'model_api_key_mode': model_api_key_mode,
            'count': 0,
            'input_tokens': 0,
            'output_tokens': 0,
            'consumption_credits': Decimal('0.0'),
        })
        model_usage['count'] += 1
        model_usage['input_tokens'] += item['input_tokens'] if item['input_tokens'] is not None else 0
        model_usage['output_tokens'] += item['output_tokens'] if item['output_tokens'] is not None else 0
        model_usage['consumption_credits'] += consumption_credits
        model_usages[model_usage_key] = model_usage

    date_range = (start_date.date(), end_date.date())
    analytics_qs = ChatAnalyticsDaily.objects.filter(group=group, date__range=date_range)
    if identifier:
        analytics_qs = analytics_qs.filter(prompt_identifier=identifier)
    analytics_qs = analytics_qs.values('date', 'prompt_identifier', 'user_key').annotate(
        log_count=Count('id'),
    )
    analytics = analytics_qs.all()
    analytics_consumption_credits = Decimal('0.0')
    for analytic in analytics:
        #print(analytic)
        analytics_consumption_credits += Decimal(analytic['log_count']) * Decimal('1.0')
    total_consumption_credits += analytics_consumption_credits
    model_usages['LOG_ANALYTICS'] = {
        'use_model_id': 'LOG_ANALYTICS',
        'model_api_key_mode': 'HOSTED',
        'count': len(analytics),
        'input_tokens': 0,
        'output_tokens': 0,
        'consumption_credits': analytics_consumption_credits,
    }

    for k in model_usages.keys():
        model_usages[k]['consumption_credits'] = int(model_usages[k]['consumption_credits'])
        model_usages[k]['consumption_units'] = model_usages[k]['consumption_credits'] / Decimal('1000')

    return {
        'total_count': total_count,
        'total_input_tokens': total_input_tokens,
        'total_output_tokens': total_output_tokens,
        'total_consumption_credits': int(total_consumption_credits),
        'total_consumption_units': total_consumption_credits / Decimal('1000'),
        'date_labels': labels,
        'date_counts': date_counts,
        'model_usages': model_usages,
    }


def get_monthly_usage_last_year(group, identifier=None, months=12):
    jst = pytz.timezone('Asia/Tokyo')
    now = datetime.datetime.now(jst)
    current_month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    month_starts = []
    for offset in range(months - 1, -1, -1):
        year = current_month_start.year
        month = current_month_start.month - offset
        while month <= 0:
            year -= 1
            month += 12
        month_starts.append(current_month_start.replace(year=year, month=month))

    range_start = month_starts[0]
    if current_month_start.month == 12:
        range_end = current_month_start.replace(year=current_month_start.year + 1, month=1) - datetime.timedelta(microseconds=1)
    else:
        range_end = current_month_start.replace(month=current_month_start.month + 1) - datetime.timedelta(microseconds=1)

    monthly_usage_map = {
        month_start.strftime('%Y/%m'): {
            'label': month_start.strftime('%Y/%m'),
            'count': 0,
            'consumption_credits': 0,
        }
        for month_start in month_starts
    }

    ai_models = {ai_model.id: ai_model for ai_model in AIModel.objects.all()}
    items = get_generation_logs(range_start, range_end, group, identifier)
    for item in items:
        dt = parse_datetime(item['generated_at'])
        if is_naive(dt):
            dt = make_aware(dt, pytz.utc)
        label = dt.astimezone(jst).strftime('%Y/%m')
        if label not in monthly_usage_map:
            continue
        monthly_usage_map[label]['count'] += 1
        monthly_usage_map[label]['consumption_credits'] += int(get_consumption_credits(item, ai_models=ai_models))

    analytics_qs = ChatAnalyticsDaily.objects.filter(group=group, date__range=(range_start.date(), range_end.date()))
    if identifier:
        analytics_qs = analytics_qs.filter(prompt_identifier=identifier)
    analytics_qs = analytics_qs.values('date', 'prompt_identifier', 'user_key').annotate(log_count=Count('id'))

    for analytic in analytics_qs:
        label = analytic['date'].strftime('%Y/%m')
        if label not in monthly_usage_map:
            continue
        monthly_usage_map[label]['consumption_credits'] += int(analytic['log_count'])

    monthly_usage_list = list(reversed(list(monthly_usage_map.values())))
    total_consumption_credits = sum(item['consumption_credits'] for item in monthly_usage_list)

    return {
        'monthly_usages': monthly_usage_list,
        'total_consumption_credits': total_consumption_credits,
    }
