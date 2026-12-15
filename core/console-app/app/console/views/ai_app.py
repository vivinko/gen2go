import os
from django.shortcuts import render, redirect
from django.http import Http404
from django.urls import reverse
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from guardian.core import ObjectPermissionChecker as checker
from guardian.shortcuts import get_objects_for_group
from django.forms import Form
import logging
import re
from accounts.utils import *
from ..models import *
from ..forms import *
from ..consts import *
from ..utils import *

logger = logging.getLogger('gen2go')

def index(request):
    object_list = get_objects_for_group(get_current_group(request), 'console.view_prompt').order_by('id')
    apps = []
    for obj in object_list:
        if obj.use_ai_app:
            apps.append(obj)
    return render(request, 'console/ai_app_index.html', {
        'apps': apps,
    })

def run(request, identifier):
    current_group = get_current_group(request)
    if settings.SAAS_FEATURES_ENABLED and os.environ.get('KNOWLEDGE_CHAT_NO_CHARGE_PLAN') != '1':
        group_profile = GroupProfile.objects.filter(group=current_group).first()
        if group_profile.charge_plan == GroupProfile.CHARGE_PLAN_NO_CHARGE_PLAN:
            messages.warning(request, 'AIアプリを使用するにはプランを変更してください。')
            return redirect(reverse('change_plan'))
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    debug = False
    debugs = Config.objects.filter(group=current_group, config_key='save_generation_log').first()
    if debugs:
        debug = debugs.config_value == '1'

    matches = re.findall(r'\{(.*?)\}', prompt.system_message)
    form = Form()
    for match in matches:
        items = match.split(':')
        name = items[0]
        if name[0] == '%':
            continue
        label = items[1] if len(items) > 1 else name
        if len(items) > 3 and items[2] == 'select':
            form.fields[name] = forms.ChoiceField(label=label, widget=forms.Select(attrs={'class': 'app-run-param form-select'}), choices=[(item, item) for item in items[3].split(',')])
        elif len(items) > 3 and items[2] == 'radio':
            form.fields[name] = forms.ChoiceField(label=label, widget=forms.RadioSelect(attrs={'class': 'app-run-param'}), choices=[(item, item) for item in items[3].split(',')])
        elif len(items) > 3 and items[2] == 'checkbox':
            form.fields[name] = forms.MultipleChoiceField(label=label, widget=forms.CheckboxSelectMultiple(attrs={'class': 'app-run-param'}), choices=[(item, item) for item in items[3].split(',')])
        elif len(items) > 2 and items[2] == 'date':
            form.fields[name] = forms.DateField(label=label, widget=forms.DateInput(attrs={'type': 'date', 'class': 'app-run-param form-control'}))
        elif len(items) > 2 and items[2] == 'datetime':
            form.fields[name] = forms.DateTimeField(label=label, widget=forms.DateTimeInput(attrs={'type': 'datetime-local', 'class': 'app-run-param form-control'}))
        elif len(items) > 2 and items[2] == 'textarea':
            form.fields[name] = forms.CharField(label=label, widget=forms.Textarea(attrs={'class': 'app-run-param form-control', 'rows': 4}))
        else:
            form.fields[name] = forms.CharField(label=label, widget=forms.TextInput(attrs={'class': 'app-run-param form-control'}))

    return render(request, 'console/ai_app_run.html', {
        'prompt': prompt,
        'enable_attachment': prompt.use_model.support_image,
        'enable_pdf': prompt.use_model.support_pdf or prompt.use_model.support_image,
        'user_hash': get_user_hash(request),
        'debug': debug,
        'form': form,
    })
