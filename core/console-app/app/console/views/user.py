import os
from django.shortcuts import render
from django.forms import inlineformset_factory
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from console.models import *
import json
from apps.forms import UserConfigForm, UserInlineFormSet
from accounts.utils import *
from console.utils import require_management_api_key
from console.consts import USER_CONFIG_ITEMS
from django.contrib.auth.models import Group
from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse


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


@csrf_exempt
def group_user_keys_json(request):
    require_management_api_key(request)
    payload = json.loads(request.body)
    group_id = payload.get('group_id', None)
    if group_id is None:
        raise ValidationError
    group = Group.objects.get(pk=group_id)
    if group is None:
        raise ValidationError
    users = group.user_set.all()
    group_user_keys = {}
    for user in users:
        user_hash = generate_user_hash(user)
        group_user_keys[user_hash] = {
            'username': f"{user.last_name} {user.first_name}",
            'email': user.email,
        }
    return JsonResponse(group_user_keys)
