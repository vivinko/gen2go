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
from group_invitations.utils import get_invitation_model
from cryptography.fernet import Fernet
import base64
import logging
from ..models import *
from ..forms import *
from accounts.utils import *
from saas.utils import is_saas_admin

logger = logging.getLogger('gen2go')

def index(request):
    if request.user.is_authenticated:
        current_group = get_current_group(request)
        prompts = get_objects_for_group(current_group, 'console.view_prompt', Prompt)
        prompt_count = len(prompts)
        chat_count = 0
        for prompt in prompts:
            if prompt.use_chat:
                chat_count += 1
        knowledge_store_count = len(get_objects_for_group(current_group, 'console.view_knowledgestore', KnowledgeStore))
        User = get_user_model()
        user_count = User.objects.count()
        group_profile = GroupProfile.objects.filter(group=current_group).first()
        charge_user_count = 0
        if is_saas_admin(group_profile):
            group_profiles = GroupProfile.objects.all()
            for gp in group_profiles:
                if gp.is_paid_user():
                    charge_user_count += 1
        consumption_alert = None
        if group_profile:
            thresholds = {
                GroupProfile.CHARGE_PLAN_NO_CHARGE_PLAN: 100,
                GroupProfile.CHARGE_PLAN_PAID: 10000,
                GroupProfile.CHARGE_PLAN_PAID_BUSINESS: 50000,
            }
            threshold = thresholds.get(group_profile.effective_charge_plan)
            credits = group_profile.monthly_consumption_credits or 0
            if threshold is not None and credits > threshold:
                plan_label = dict(GroupProfile.CHARGE_PLAN_CHOICES).get(group_profile.charge_plan, group_profile.charge_plan)
                consumption_alert = {
                    'current': credits,
                    'threshold': threshold,
                    'plan_label': plan_label,
                    'plan_code': group_profile.charge_plan,
                    'updated_at': group_profile.monthly_consumption_updated_at,
                }
        return render(request, 'console/index.html', {
            'prompt_count': prompt_count,
            'knowledge_store_count': knowledge_store_count,
            'chat_count': chat_count,
            'user_count': user_count,
            'charge_user_count': charge_user_count,
            'consumption_alert': consumption_alert,
        })
    else:
        return redirect(reverse('account_login'))

def change_current_group(request, owner_user_name):
    owner_user = get_user_model().objects.filter(username=owner_user_name).first()
    if owner_user:
        group_profile = GroupProfile.objects.filter(owner_user=owner_user).first()
        if group_profile:
            current_group = group_profile.group
            serialized = serialize('json', [current_group,])
            cipher_suite = Fernet(settings.SERIALIZE_KEY)
            encrypted = cipher_suite.encrypt(serialized.encode())
            request.session['current_group'] = base64.urlsafe_b64encode(encrypted).decode('utf-8')
            name = current_group.name
            if group_profile.company_name is not None and group_profile.company_name != '':
                name = group_profile.company_name
            elif group_profile.owner_user:
                name = '%s のグループ' % group_profile.owner_user.username
            messages.success(request, '%s を使用中に変更しました。' % name)
        else:
            messages.error(request, '指定のグループが存在しないため、使用中のグループの変更ができませんでした。')
    else:
        messages.error(request, '指定のグループが存在しないため、使用中のグループの変更ができませんでした。')
    return redirect(reverse('index'))

def profile_settings(request):
    profile = Profile.objects.filter(user=request.user).first()
    if profile is None:
        profile = Profile.objects.create(user=request.user)
        assign_perm('console.view_profile', request.user, profile)
        assign_perm('console.change_profile', request.user, profile)
    if request.method == 'POST':
        form = ProfileForm(request.POST, instance=profile)
        if form.is_valid():
            user = request.user
            profile = form.save(commit=False)
            profile.user = user
            profile.save()
            user.first_name = profile.first_name
            user.last_name = profile.last_name
            user.save()
            messages.success(request, 'ログインユーザー設定を保存しました。')
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = ProfileForm(instance=profile)
    return render(request, 'console/profile_settings.html', {
        'form': form
    })

def profile_account(request):
    group_profile = GroupProfile.objects.filter(group=get_current_group(request)).first()
    if group_profile is None:
        group_profile = GroupProfile.objects.create(group=get_current_group(request))
        assign_perm('console.view_groupprofile', get_current_group(request), group_profile)
        assign_perm('console.change_groupprofile', get_current_group(request), group_profile)
    if request.method == 'POST':
        form = GroupProfileForm(request.POST, instance=group_profile)
        if form.is_valid():
            group_profile = form.save(commit=False)
            group_profile.user = request.user
            group_profile.save()
            messages.success(request, 'グループ設定を保存しました。')
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = GroupProfileForm(instance=group_profile)
    return render(request, 'console/profile_account.html', {
        'form': form
    })

def profile_configs(request):
    items = []
    group = get_current_group(request)
    group_profile = GroupProfile.objects.filter(group=group).first()
    for key in CONFIG_ITEMS.keys():
        # グループごとのAPIキーはSaaS機能でだけ使う（既定の構成では.envのAPIキーを使う）
        if CONFIG_ITEMS[key].get('saas_only') and not settings.SAAS_FEATURES_ENABLED:
            continue
        if 'ALL' in CONFIG_ITEMS[key]['charge_plan'] or group_profile.effective_charge_plan in CONFIG_ITEMS[key]['charge_plan']:
            items.append({
                'config_key': key,
                'config_value': CONFIG_ITEMS[key]['default'] if 'default' in CONFIG_ITEMS[key] else '',
            })
    configs = get_objects_for_group(get_current_group(request), 'console.change_config', Config)
    exists_keys = []
    for config in configs:
        exists_keys.append(config.config_key)
    for item in items:
        if not item['config_key'] in exists_keys:
            config = Config.objects.create(group=get_current_group(request), config_key=item['config_key'], config_value=item['config_value'])
            assign_perm('console.change_config', get_current_group(request), config)
    for config in configs:
        if not config.config_key in [item['config_key'] for item in items]:
            config.delete()

    ConfigFormset = inlineformset_factory(Group, Config, form=ConfigForm, formset=GroupInlineFormSet, extra=0, can_delete=False, can_order=False)

    if request.method == 'POST':
        formset = ConfigFormset(request.POST, instance=get_current_group(request), group=get_current_group(request))

        if formset.is_valid():
            for form in formset:
                config = form.save(commit=False)
                if checker(get_current_group(request)).has_perm('console.change_config', config):
                    config.save()
                else:
                    raise PermissionDenied
            messages.success(request, '動作設定を保存しました。')
        else:
            messages.error(request, '入力エラーがあります。')
            messages.error(request, formset.errors)
    else:
        formset = ConfigFormset(instance=get_current_group(request), group=get_current_group(request))

    return render(request, 'console/profile_configs.html', {
        'formset': formset,
        'config_items': CONFIG_ITEMS,
    })

def profile_group_members(request):
    group = get_current_group(request)
    GroupInvitation = get_invitation_model()
    GroupMemberFormSet = formset_factory(GroupMemberForm, extra=0)
    form = GroupMemberInviteForm()

    if request.method == 'POST':
        if 'invitation_user_email' in request.POST:
            form = GroupMemberInviteForm(request.POST)
            if form.is_valid():
                email = form.cleaned_data['invitation_user_email']
                role = form.cleaned_data['invitation_user_role']
                active_count = GroupInvitation.objects.filter(accepted=False, email=email, group=group).count()
                if active_count > 0:
                    messages.error(request, '現在有効な招待があるため、新たな招待はできません。')
                    return redirect(reverse('profile_group_members'))
                user = get_user_model().objects.filter(email=email).first()
                if user is None:
                    messages.error(request, '入力されたメールドレスのユーザーは存在しません。先にユーザーを作成してから招待してください。')
                    return redirect(reverse('profile_group_members'))
                if group in user.groups.all():
                    messages.warning(request, '指定のユーザーは既にグループに存在します。')
                    return redirect(reverse('profile_group_members'))
                invite = GroupInvitation.create(
                    email,
                    inviter=request.user,
                    group=group,
                    role=role,
                )
                inviter_name = '%s %s' % (request.user.last_name, request.user.first_name)
                group_name = get_group_name(group)
                invite.send_invitation(request, inviter_name=inviter_name, group_name=group_name)
                messages.success(request, '指定のメールアドレスに招待メールが送信されました。')
                return redirect(reverse('profile_group_members'))
        else:
            formset = GroupMemberFormSet(request.POST)
            if formset.is_valid():
                for member in formset:
                    if member.cleaned_data['type'] == 'member':
                        user = get_user_model().objects.get(pk=member.cleaned_data['id'])
                        group_member_role = GroupMemberRole.objects.filter(user=user).first()
                        if group_member_role:
                            group_member_role.role = member.cleaned_data['role']
                        else:
                            group_member_role = GroupMemberRole()
                            group_member_role.group = group
                            group_member_role.user = user
                            group_member_role.role = member.cleaned_data['role']
                        group_member_role.save()
                    elif member.cleaned_data['type'] == 'invitee':
                        invitation = GroupInvitation.objects.get(pk=member.cleaned_data['id'])
                        invitation.role = member.cleaned_data['role']
                        invitation.save()

    group_profile = GroupProfile.objects.filter(group=group).first()
    owner_user = group_profile.owner_user
    group_members = []
    users = group.user_set.all()
    for user in users:
        role = 'CREATOR'
        if user == owner_user:
            role = 'OWNER'
        else:
            group_member_role = GroupMemberRole.objects.filter(user=user).first()
            if group_member_role:
                role = group_member_role.role
        group_members.append({
            'id': user.pk,
            'type': 'owner' if user == owner_user else 'member',
            'name': '%s %s' % (user.last_name, user.first_name),
            'email': user.email,
            'role': role,
        })
    active_invitation = GroupInvitation.objects.filter(accepted=False, group=group)
    for invitee in active_invitation:
        group_members.append({
            'id': invitee.pk,
            'type': 'invitee',
            'name': '',
            'email': invitee.email,
            'role': invitee.role,
        })
    formset = GroupMemberFormSet(initial=group_members)
    return render(request, 'console/profile_group_members.html', {
        'group_owner': owner_user,
        'form': form,
        'formset': formset,
        'roles': GroupMemberRole.ROLE_CHOICES,
    })

def remove_user_from_group(request):
    group = get_current_group(request)
    email = request.POST.get('email')
    user_type = request.POST.get('user_type')
    if user_type == 'member':
        user = get_user_model().objects.filter(email=email).first()
        if user is None:
            messages.error(request, 'グループから削除するユーザーが見つかりませんでした。')
            return redirect(reverse('profile_group_members'))
        group_member_role = GroupMemberRole.objects.filter(group=group, user=user).first()
        #print('group:', group, 'user:', user, 'group_member_role:', group_member_role)
        if group_member_role:
            group_member_role.delete()
        group.user_set.remove(user)
        messages.success(request, 'グループからユーザーを削除しました。')
    elif user_type == 'invitee':
        GroupInvitation = get_invitation_model()
        invitation = GroupInvitation.objects.filter(email=email, group=group, accepted=False).first()
        if invitation is None:
            messages.error(request, '招待中のユーザーが見つかりませんでした。')
            return redirect(reverse('profile_group_members'))
        invitation.delete()
        messages.success(request, '招待を取り消しました。')
    return redirect(reverse('profile_group_members'))
