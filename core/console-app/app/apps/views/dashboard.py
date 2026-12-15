from django.shortcuts import render, redirect
from django.urls import reverse
from django.forms import inlineformset_factory, formset_factory
from django.contrib.auth.models import Group
from django.contrib import messages
from django.core.serializers import serialize
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from guardian.core import ObjectPermissionChecker as checker
from guardian.shortcuts import get_objects_for_group, assign_perm
from cryptography.fernet import Fernet
import base64
from ..models import *
from ..forms import *
from accounts.utils import *

def index(request):
    if request.user.is_authenticated:
        object_list = get_objects_for_group(get_current_group(request), 'console.view_prompt').order_by('id')
        apps = []
        chats = []
        for obj in object_list:
            if obj.use_ai_app:
                apps.append(obj)
            if obj.use_chat:
                chats.append(obj)
        return render(request, 'apps/index.html', {
            'apps': apps,
            'chats': chats,
        })
    else:
        return redirect(reverse('account_login'))

def user_configs(request):
    items = []
    user = request.user
    for key in USER_CONFIG_ITEMS.keys():
        items.append({
            'config_key': key,
            'config_value': USER_CONFIG_ITEMS[key]['default'] if 'default' in USER_CONFIG_ITEMS[key] else '',
        })
    user_configs = UserConfig.objects.filter(user=user)
    exists_keys = []
    for user_config in user_configs:
        exists_keys.append(user_config.config_key)
    for item in items:
        if not item['config_key'] in exists_keys:
            config = UserConfig.objects.create(user=user, config_key=item['config_key'], config_value=item['config_value'])

    UserConfigFormset = inlineformset_factory(get_user_model(), UserConfig, form=UserConfigForm, formset=UserInlineFormSet, extra=0, can_delete=False, can_order=False)

    if request.method == 'POST':
        formset = UserConfigFormset(request.POST, instance=user, user=user)

        if formset.is_valid():
            for form in formset:
                config = form.save(commit=False)
                config.save()
            messages.success(request, 'ユーザー設定を保存しました。')
        else:
            messages.error(request, '入力エラーがあります。')
            messages.error(request, formset.errors)
    else:
        formset = UserConfigFormset(instance=user, user=user)

    return render(request, 'apps/user_configs.html', {
        'formset': formset,
        'config_items': USER_CONFIG_ITEMS,
    })
