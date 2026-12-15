import json
from django.shortcuts import render, redirect
from django.contrib import messages
from django.urls import reverse
from django.conf import settings
from guardian.shortcuts import get_objects_for_group
from accounts.utils import *
import os
from ..models import *
from ..forms import *
from ..consts import *
from ..utils import *

def index(request, identifier=None):
    current_group = get_current_group(request)
    if settings.SAAS_FEATURES_ENABLED and os.environ.get('KNOWLEDGE_CHAT_NO_CHARGE_PLAN') != '1':
        group_profile = GroupProfile.objects.filter(group=current_group).first()
        if group_profile.charge_plan == GroupProfile.CHARGE_PLAN_NO_CHARGE_PLAN:
            messages.warning(request, 'ナレッジチャットを使用するにはプランを変更してください。')
            return redirect(reverse('change_plan'))
    object_list = get_objects_for_group(current_group, 'console.view_prompt')
    prompts = []
    prompt_params = {}
    for prompt in object_list:
        if prompt.use_chat:
            try:
                model_options = json.loads(prompt.use_model.options) if prompt.use_model.options else {}
            except json.JSONDecodeError:
                model_options = {}
            prompts.append((str(prompt.identifier), prompt.name))
            prompt_params[str(prompt.identifier)] = {
                'enable_attachment': prompt.use_model.support_image,
                'enable_pdf': prompt.use_model.support_pdf or prompt.use_model.support_image,
                'initial_message': prompt.initial_message,
                'ai_model_name': prompt.use_model.name,
                'ai_model_class': prompt.use_model.ai_model_class,
                'reasoning_efforts': model_options.get('reasoning', {}).get('effort_types', []),
                'reasoning_effort_default': model_options.get('reasoning', {}).get('default_effort', ''),
                'auto_suggest': prompt.use_auto_suggest,
                'image_generation': prompt.use_image_model is not None,
            }
    opening_prompt = None
    if identifier:
        opening_prompt = str(identifier)
    else:
        default_chat_prompt = Config.objects.filter(group=current_group, config_key='default_chat_prompt').first()
        if default_chat_prompt:
            opening_prompt = default_chat_prompt.config_value
    sidebar_days = Config.objects.filter(group=current_group, config_key='chat_sidebar_days').first()
    if sidebar_days and sidebar_days.config_value != '':
        sidebar_days = sidebar_days.config_value
    else:
        sidebar_days = 7
    debug = False
    debugs = Config.objects.filter(group=current_group, config_key='save_generation_log').first()
    if debugs:
        debug = debugs.config_value == '1'
    return render(request, 'console/chat_index.html', {
        'prompts': prompts,
        'prompt_params': json.dumps(prompt_params),
        'user_hash': get_user_hash(request),
        'opening_prompt': opening_prompt,
        'sidebar_days': sidebar_days,
        'debug': debug,
    })

def multi_chat(request):
    current_group = get_current_group(request)
    if settings.SAAS_FEATURES_ENABLED and os.environ.get('KNOWLEDGE_CHAT_NO_CHARGE_PLAN') != '1':
        group_profile = GroupProfile.objects.filter(group=current_group).first()
        if group_profile.charge_plan == GroupProfile.CHARGE_PLAN_NO_CHARGE_PLAN:
            messages.warning(request, 'ナレッジチャットを使用するにはプランを変更してください。')
            return redirect(reverse('change_plan'))
    if request.method == 'POST':
        selected_identifiers = request.POST.getlist('selected_identifier')
        names = []
        enable_attachment = True
        enable_pdf = True
        for identifier in selected_identifiers:
            prompt = Prompt.objects.filter(identifier=identifier).first()
            names.append(prompt.name)
            if enable_attachment:
                if not prompt.use_model.support_image:
                    enable_attachment = False
            if enable_pdf:
                if not prompt.use_model.support_pdf and not prompt.use_model.support_image:
                    enable_pdf = False
        return render(request, 'console/multi_chat.html', {
            'selected_identifiers': json.dumps(selected_identifiers),
            'title': ' / '.join(names),
            'enable_attachment': enable_attachment,
            'enable_pdf': enable_pdf,
            'user_hash': get_user_hash(request),
        })
    else:
        object_list = get_objects_for_group(get_current_group(request), 'console.view_prompt').filter(use_chat=True).order_by('id')
        return render(request, 'console/multi_chat_select.html', {
            'object_list': object_list,
        })
