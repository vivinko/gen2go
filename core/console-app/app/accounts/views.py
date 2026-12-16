from django.http import JsonResponse
from django.contrib.auth import authenticate
from django.views.decorators.csrf import csrf_exempt
from django.core.exceptions import ValidationError
import json
from guardian.shortcuts import get_objects_for_group
from console.models import *
from accounts.utils import *

@csrf_exempt
def auth(request):
    payload = json.loads(request.body)
    email = payload.get('email', None)
    password = payload.get('password', None)
    if email is None or password is None:
        raise ValidationError('email or password is None')
    user = authenticate(request, username=email, password=password)
    if user is None:
        raise ValidationError('authenticate error')

    current_group = get_default_group_by_user(user)
    group_profile = GroupProfile.objects.filter(group=current_group).first()
    prompts = []
    prompt_params = {}
    if group_profile.effective_charge_plan != GroupProfile.CHARGE_PLAN_NO_CHARGE_PLAN:
        object_list = get_objects_for_group(current_group, 'console.view_prompt')
        for prompt in object_list:
            if prompt.use_chat:
                prompts.append((str(prompt.identifier), prompt.name))
                prompt_params[str(prompt.identifier)] = {
                    'enable_attachment': prompt.use_model.support_image,
                    'enable_pdf': prompt.use_model.support_pdf or prompt.use_model.support_image,
                    'api_key': prompt.api_key,
                }
    default_chat_prompt = Config.objects.filter(group=current_group, config_key='default_chat_prompt').first()

    return JsonResponse({
        'user_id': user.pk,
        'username': user.get_username(),
        'first_name': user.first_name,
        'last_name': user.last_name,
        'prompts': prompts,
        'prompt_params': prompt_params,
        'default_chat_prompt': default_chat_prompt.config_value if default_chat_prompt else None,
        'user_hash': generate_user_hash(user),
    })
