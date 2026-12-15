from django.conf import settings
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.contrib.auth.models import User, Group
from guardian.shortcuts import assign_perm
from group_invitations.signals import *
from group_invitations.exceptions import *
from core.middleware.request import get_current_request
import logging
from .models import *
from .consts import *

logger = logging.getLogger('gen2go')

@receiver(post_save, sender=User)
def create_user_group(sender, instance, created, **kwargs):
    if created:
        request = get_current_request()
        if request and hasattr(request, 'host') and request.host.name == 'apps':
            return
        group, _ = Group.objects.get_or_create(name=f'user_{instance.id}')
        instance.groups.add(group)
        profile = Profile.objects.create(
            user=instance,
            first_name=instance.first_name,
            last_name=instance.last_name,
        )
        assign_perm('console.view_profile', instance, profile)
        assign_perm('console.change_profile', instance, profile)
        group_profile = GroupProfile.objects.filter(group=group).first()
        group_profile.owner_user = instance
        group_profile.save()

@receiver(post_save, sender=Group)
def create_group(sender, instance, created, **kwargs):
    if created:
        request = get_current_request()
        reseller = None
        if settings.SAAS_FEATURES_ENABLED:
            from saas.signals import resolve_reseller_from_request
            reseller = resolve_reseller_from_request(request)

        for key in CONFIG_ITEMS.keys():
            value = CONFIG_ITEMS[key]['default'] if 'default' in CONFIG_ITEMS[key] else ''
            config = Config.objects.create(group=instance, config_key=key, config_value=value)
            assign_perm('manage.change_config', instance, config)

        group_profile = GroupProfile.objects.create(
            group=instance,
            name=instance.name,
            reseller=reseller,
        )
        assign_perm('console.view_groupprofile', instance, group_profile)
        assign_perm('console.change_groupprofile', instance, group_profile)

@receiver(invite_accepted)
def invite_accepted(sender, email, **kwargs):
    request = kwargs.pop('request')
    invitation = kwargs.pop('invitation', None)
    if invitation is None:
        raise InvitationNotFound
    user = User.objects.filter(email=email).first()
    if user is None:
        raise UserEmailNotFound
    if request.user.email != user.email:
        raise UserNotMatch
    invitation.group.user_set.add(user)
