from django.core.serializers import deserialize
from django.conf import settings
from cryptography.fernet import Fernet, InvalidToken
import base64
import hashlib
from console.models import *
from console.exceptions import AppsUserNoGroupException

def get_default_group_by_user(user):
    owner_group_profile = GroupProfile.objects.filter(owner_user=user).first()
    if owner_group_profile:
        return owner_group_profile.group
    return user.groups.first()

def get_default_group(request):
    return get_default_group_by_user(request.user)

def get_assigned_groups(request):
    return request.user.groups.all()

def get_current_group(request):
    current_group = request.session.get('current_group', None)
    if current_group:
        try:
            encrypted = base64.urlsafe_b64decode(current_group.encode('utf-8'))
            cipher_suite = Fernet(settings.SERIALIZE_KEY)
            serialized = cipher_suite.decrypt(encrypted)
            for obj in deserialize('json', serialized):
                return obj.object
        except (InvalidToken, ValueError):
            # DJANGO_SERIALIZE_KEYを入れ替えた後の古いセッションなど、復号できない値は捨てて
            # 既定のグループに戻す。
            request.session.pop('current_group', None)
    default_group = get_default_group(request)
    if default_group is None:
        raise AppsUserNoGroupException
    return default_group

def generate_user_hash(user):
    data = f'{user.pk}_{user.username}_{user.date_joined.isoformat()}'
    salted_data = settings.SECRET_KEY.encode() + data.encode()
    hash_object = hashlib.sha384(salted_data)
    hex_dig = hash_object.hexdigest()
    return hex_dig

def get_user_hash(request):
    user = request.user
    if user is None:
        return None
    return generate_user_hash(user)

def get_group_user_keys(request):
    group_user_keys = {}
    group = get_current_group(request)
    users = group.user_set.all()
    for user in users:
        user_hash = generate_user_hash(user)
        group_user_keys[user_hash] = user
    return group_user_keys

def get_group_name(group):
    name = group.name
    profile = GroupProfile.objects.get(pk=group.pk)
    if profile.company_name is not None and profile.company_name != '':
        name = profile.company_name
    elif profile.owner_user:
        name = '%s のグループ' % profile.owner_user.username
    return name

def get_my_role(request):
    group = get_current_group(request)
    profile = GroupProfile.objects.get(pk=group.pk)
    if profile.owner_user == request.user:
        return 'OWNER'
    group_member_role = GroupMemberRole.objects.filter(group=group, user=request.user).first()
    if group_member_role:
        return group_member_role.role
    return 'CREATOR'
