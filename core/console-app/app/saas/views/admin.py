from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied
from django.contrib.auth.models import Group
from django.db.models import Subquery, OuterRef
import json
from console.models import *
from accounts.utils import *
from console.charge_utils import get_usage, get_monthly_usage_last_year
from console.utils import get_date_term
from accounts.utils import get_group_name
from saas.forms import AdminGroupProfileForm
from saas.utils import is_saas_admin


def admin_user_list(request):
    group = get_current_group(request)
    group_profile = GroupProfile.objects.filter(group=group).first()
    if not is_saas_admin(group_profile):
        raise PermissionDenied

    User = get_user_model()
    # Base queryset with annotations (LEFT OUTER JOIN via Subquery) to avoid N+1
    gp_qs = GroupProfile.objects.filter(owner_user=OuterRef('pk')).order_by('id')
    member_qs = GroupMemberRole.objects.filter(user=OuterRef('pk')).order_by('created_at')
    users_qs = (
        User.objects
        .annotate(
            gp_id=Subquery(gp_qs.values('id')[:1]),
            gp_charge_plan=Subquery(gp_qs.values('charge_plan')[:1]),
            gp_group_id=Subquery(gp_qs.values('group_id')[:1]),
            gp_company_name=Subquery(gp_qs.values('company_name')[:1]),
            gp_reseller_id=Subquery(gp_qs.values('reseller_id')[:1]),
            gp_reseller_name=Subquery(gp_qs.values('reseller__name')[:1]),
            gp_monthly_consumption_credits=Subquery(gp_qs.values('monthly_consumption_credits')[:1]),
            gp_monthly_consumption_updated_at=Subquery(gp_qs.values('monthly_consumption_updated_at')[:1]),
            member_group_id=Subquery(member_qs.values('group_id')[:1]),
        )
        .order_by('-date_joined')
    )

    # 請求プラン絞り込み
    selected_plan = request.GET.get('plan')
    valid_plans = [v for v, _ in GroupProfile.CHARGE_PLAN_CHOICES]
    if selected_plan == '':
        selected_plan = None
    if selected_plan and selected_plan not in valid_plans:
        selected_plan = None
    if selected_plan:
        users_qs = users_qs.filter(gp_charge_plan=selected_plan)

    # Fetch related groups in bulk
    group_ids = [u.gp_group_id for u in users_qs if u.gp_group_id]
    member_group_ids = [u.member_group_id for u in users_qs if getattr(u, 'member_group_id', None)]
    combined_group_ids = list({gid for gid in group_ids + member_group_ids if gid})
    groups_map = {g.id: g for g in Group.objects.filter(id__in=combined_group_ids)}
    group_profiles_map = {
        gp.group_id: gp for gp in GroupProfile.objects.filter(group_id__in=combined_group_ids)
    }

    rows = []
    for u in users_qs:
        charge_plan_label = '—'
        group_name = '—'
        member_group_name = None
        if u.gp_id:
            # charge plan label from code
            charge_plan_label = dict(GroupProfile.CHARGE_PLAN_CHOICES).get(u.gp_charge_plan, '—')
            if u.gp_group_id and u.gp_group_id in groups_map:
                base_name = groups_map[u.gp_group_id].name
                if u.gp_company_name:
                    group_name = u.gp_company_name
                elif u.gp_group_id in group_profiles_map and group_profiles_map[u.gp_group_id].company_name:
                    group_name = group_profiles_map[u.gp_group_id].company_name
                else:
                    group_name = f"{u.username} のグループ"
                # fallback to group's name if needed
                if group_name is None or group_name == '':
                    group_name = base_name
        elif getattr(u, 'member_group_id', None) and u.member_group_id in groups_map:
            member_group_name = groups_map[u.member_group_id].name
            if u.member_group_id in group_profiles_map and group_profiles_map[u.member_group_id].company_name:
                member_group_name = group_profiles_map[u.member_group_id].company_name
            group_name = member_group_name
        rows.append({
            'user_id': u.id,
            'username': u.username,
            'email': u.email,
            'date_joined': u.date_joined,
            'is_active': u.is_active,
            'charge_plan_label': charge_plan_label,
            'charge_plan_code': u.gp_charge_plan if u.gp_id else None,
            'group_profile_id': u.gp_id,
            'group_id': u.gp_group_id,
            'group_name': group_name,
            'reseller_id': u.gp_reseller_id,
            'reseller_name': u.gp_reseller_name,
            'monthly_consumption_credits': u.gp_monthly_consumption_credits if u.gp_id else None,
            'monthly_consumption_updated_at': u.gp_monthly_consumption_updated_at if u.gp_id else None,
            'member_group_id': u.member_group_id if hasattr(u, 'member_group_id') else None,
            'member_group_name': member_group_name,
        })

    return render(request, 'saas/admin_user_list.html', {
        'rows': rows,
        'plan_choices': GroupProfile.CHARGE_PLAN_CHOICES,
        'selected_plan': selected_plan or '',
    })


def admin_group_edit(request, group_id: int):
    group = get_current_group(request)
    group_profile = GroupProfile.objects.filter(group=group).first()
    if not is_saas_admin(group_profile):
        raise PermissionDenied

    target_group = get_object_or_404(Group, pk=group_id)
    target_group_profile = GroupProfile.objects.select_related('reseller').filter(group=target_group).first()

    if not target_group_profile:
        messages.error(request, '対象グループの設定が見つかりません。')
        return redirect('admin_user_list')

    if request.method == 'POST':
        profile_form = AdminGroupProfileForm(request.POST, instance=target_group_profile)
        if profile_form.is_valid():
            profile_form.save()
            messages.success(request, 'グループ情報を更新しました。')
            return redirect('admin_user_list')
    else:
        profile_form = AdminGroupProfileForm(instance=target_group_profile)

    return render(request, 'saas/admin_group_edit.html', {
        'profile_form': profile_form,
        'target_group': target_group,
        'target_group_profile': target_group_profile,
    })


def admin_group_usage(request, group_id: int):
    group = Group.objects.filter(pk=group_id).first()
    if not group:
        raise PermissionDenied
    # 権限: 現在のグループのオーナーがSaaS運営者のみ
    current_group = get_current_group(request)
    current_profile = GroupProfile.objects.filter(group=current_group).first()
    if not is_saas_admin(current_profile):
        raise PermissionDenied
    target_group_profile = GroupProfile.objects.filter(group=group).first()
    if not target_group_profile:
        raise PermissionDenied

    (start_date, end_date) = get_date_term(request)
    usage = get_usage(start_date, end_date, group)

    # Build labels and data series in consistent order
    labels = usage['date_labels']
    data_series = [usage['date_counts'][label] for label in labels]
    y_max = int(max(data_series) * 1.2) if data_series else 0

    model_usages_data = []
    for key in usage['model_usages'].keys():
        model_usages_data.append(usage['model_usages'][key])

    return render(request, 'saas/admin_group_usage.html', {
        'group_name': get_group_name(group),
        'charge_plan_label': target_group_profile.get_charge_plan_display(),
        'group_id': group.id,
        'start_date': start_date.isoformat(),
        'end_date': end_date.isoformat(),
        'labels': json.dumps(labels),
        'data': json.dumps(data_series),
        'y_max': y_max,
        'total_count': usage['total_count'],
        'total_consumption_credits': usage['total_consumption_credits'],
        'model_usages_data': model_usages_data,
        'ai_models': AIModel.get_dict(),
    })


def admin_group_usage_monthly(request, group_id: int):
    group = Group.objects.filter(pk=group_id).first()
    if not group:
        raise PermissionDenied
    current_group = get_current_group(request)
    current_profile = GroupProfile.objects.filter(group=current_group).first()
    if not is_saas_admin(current_profile):
        raise PermissionDenied
    target_group_profile = GroupProfile.objects.filter(group=group).first()
    if not target_group_profile:
        raise PermissionDenied

    usage = get_monthly_usage_last_year(group)

    return render(request, 'saas/admin_group_usage_monthly.html', {
        'group_name': get_group_name(group),
        'charge_plan_label': target_group_profile.get_charge_plan_display(),
        'group_id': group.id,
        'monthly_usages': usage['monthly_usages'],
        'total_consumption_credits': usage['total_consumption_credits'],
    })
