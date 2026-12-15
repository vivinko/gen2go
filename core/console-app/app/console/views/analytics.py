import json
from django.shortcuts import render
from django.core.exceptions import PermissionDenied
from django.utils.safestring import mark_safe
from accounts.utils import *
from ..models import *
from ..utils import get_date_term


def _merge_count(dst, src):
    if not src:
        return
    for key, value in src.items():
        try:
            dst[key] = dst.get(key, 0) + int(value)
        except (TypeError, ValueError):
            continue


def index(request, identifier=None):
    """
    日次集計テーブル(ChatAnalyticsDaily)を使ったログ分析ビュー。
    - 期間とプロンプトで絞り込み
    - デフォルトは全ユーザー集計(user_key NULL)
    - 任意でユーザーキーを指定して個別分析
    """
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied

    group = get_current_group(request)
    prompt_names = Prompt.get_dict(get_assigned_groups(request))

    # filters
    prompt_param = str(identifier) if identifier else ''
    prompt_ids = [prompt_param] if prompt_param else []
    user_param = request.GET.get('user_key', '')
    user_key = user_param if user_param not in ('', '__all', '__public') else None

    start_date, end_date = get_date_term(request)

    # ナレッジチャット有効なプロンプトのみ
    prompts_queryset = Prompt.objects.filter(group=group, use_chat=True, use_chat_analytics=True).order_by('name')

    # プロンプト未指定なら入力促しだけ表示
    if not prompt_ids:
        return render(request, 'console/log_analytics.html', {
            'needs_prompt': True,
            'prompts': prompts_queryset,
            'start_date': start_date,
            'end_date': end_date,
            'selected_prompt': '',
            'selected_user_key': user_param,
            # グラフ用ダミー
            'labels': mark_safe(json.dumps([])),
            'msg_series': mark_safe(json.dumps([])),
            'token_series': mark_safe(json.dumps([])),
        })

    date_range = (start_date.date(), end_date.date())
    base_qs = ChatAnalyticsDaily.objects.filter(group=group, date__range=date_range, prompt_identifier__in=prompt_ids)

    if user_param == '__public':
        qs = base_qs.filter(user_key__isnull=True)
    elif user_param in ('', '__all'):
        qs = base_qs  # 全ユーザー集計（公開＋個別を合算）
    else:
        qs = base_qs.filter(user_key=user_key)

    records = list(qs.order_by('date'))

    daily = {}
    keyword_counts = {}
    topic_counts = {}
    sample_questions = []
    prompt_stats = {}
    latency_values = []

    for rec in records:
        date_key = rec.date.strftime('%Y-%m-%d')
        bucket = daily.setdefault(date_key, {'msg_count': 0, 'turn_count': 0, 'token_in': 0, 'token_out': 0})
        bucket['msg_count'] += rec.msg_count or 0
        bucket['turn_count'] += rec.turn_count or 0
        bucket['token_in'] += rec.token_in_sum or 0
        bucket['token_out'] += rec.token_out_sum or 0

        _merge_count(keyword_counts, rec.keywords)
        _merge_count(topic_counts, rec.topics)

        if rec.sample_questions:
            for q in rec.sample_questions:
                if q not in sample_questions:
                    sample_questions.append(q)

        pkey = str(rec.prompt_identifier)
        pstat = prompt_stats.setdefault(pkey, {'msg_count': 0, 'turn_count': 0, 'token_in': 0, 'token_out': 0})
        pstat['msg_count'] += rec.msg_count or 0
        pstat['turn_count'] += rec.turn_count or 0
        pstat['token_in'] += rec.token_in_sum or 0
        pstat['token_out'] += rec.token_out_sum or 0

        if rec.latency_avg_ms is not None:
            latency_values.append(rec.latency_avg_ms)

    # chart data
    labels = sorted(daily.keys())
    msg_series = [daily[label]['msg_count'] for label in labels] if labels else []
    token_series = [daily[label]['token_in'] + daily[label]['token_out'] for label in labels] if labels else []

    # top lists
    top_keywords = sorted(keyword_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
    top_topics = sorted(topic_counts.items(), key=lambda kv: kv[1], reverse=True)[:10]
    prompt_rows = []
    for pid, values in prompt_stats.items():
        prompt_rows.append({
            'prompt_identifier': pid,
            'prompt_name': prompt_names.get(pid, pid),
            **values,
        })
    prompt_rows.sort(key=lambda row: row['msg_count'], reverse=True)

    # user filter options
    user_keys_qs = base_qs.filter(user_key__isnull=False).values_list('user_key', flat=True).distinct()
    group_user_keys = get_group_user_keys(request)
    user_options = []
    # 公開チャット (user_key NULL)
    user_options.append({'key': '__public', 'label': '公開チャット'})
    for key in user_keys_qs:
        user_obj = group_user_keys.get(key)
        label = f'{user_obj.last_name} {user_obj.first_name}' if user_obj else key
        user_options.append({'key': key, 'label': label})

    context = {
        'start_date': start_date,
        'end_date': end_date,
        'selected_prompt': prompt_param,
        'selected_user_key': user_param or '__all',
        'prompts': prompts_queryset,
        'user_options': user_options,
        'labels': mark_safe(json.dumps(labels, ensure_ascii=False)),
        'msg_series': mark_safe(json.dumps(msg_series)),
        'token_series': mark_safe(json.dumps(token_series)),
        'total_msg_count': sum(msg_series),
        'total_turn_count': sum(d['turn_count'] for d in daily.values()) if daily else 0,
        'total_token_in': sum(d['token_in'] for d in daily.values()) if daily else 0,
        'total_token_out': sum(d['token_out'] for d in daily.values()) if daily else 0,
        'latency_avg': round(sum(latency_values) / len(latency_values), 1) if latency_values else None,
        'top_keywords': top_keywords,
        'top_topics': top_topics,
        'sample_questions': sample_questions[:20],
        'prompt_rows': prompt_rows,
        'needs_prompt': False,
    }
    return render(request, 'console/log_analytics.html', context)
