from .models import *
from accounts.utils import *

def my_groups(request):
    my_groups = []
    current_group = None
    current_group_charge_plan = None
    current_group_config = {}
    current_group_owner = None
    current_group_my_role = None
    if request.user.is_authenticated:
        try:
            current_group = get_current_group(request)
            for group in request.user.groups.all():
                profile = GroupProfile.objects.get(pk=group.pk)
                if current_group == group:
                    current_group_charge_plan = profile.effective_charge_plan
                    current_group_owner = profile.owner_user
                my_groups.append({
                    'id': group.pk,
                    'name': get_group_name(group),
                    'owner_user_name': profile.owner_user.username,
                })
            configs = Config.objects.filter(group=current_group).all()
            for config in configs:
                current_group_config[config.config_key] = config.config_value
            current_group_member_role = GroupMemberRole.objects.filter(group=current_group, user=request.user).first()
            if current_group_owner == request.user:
                current_group_my_role = 'OWNER'
            elif current_group_member_role:
                current_group_my_role = current_group_member_role.role
            else:
                current_group_my_role = 'CREATOR'
        except AppsUserNoGroupException:
            pass
    return {
        'my_groups': my_groups,
        'current_group': current_group,
        'current_group_charge_plan': current_group_charge_plan,
        'current_group_config': current_group_config,
        'current_group_owner': current_group_owner,
        'current_group_my_role': current_group_my_role,
    }