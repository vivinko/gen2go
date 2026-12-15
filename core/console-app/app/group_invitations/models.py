import datetime
from django.conf import settings
from django.contrib.sites.shortcuts import get_current_site
from console.models import GroupMemberRole, GroupProfile
from django_hosts import reverse
from django.db import models
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.translation import gettext_lazy as _
from django.contrib.auth.models import Group, User
from . import signals
from .adapters import get_invitations_adapter
from .app_settings import app_settings
from .base_invitation import AbstractBaseInvitation

class GroupInvitation(AbstractBaseInvitation):
    email = models.EmailField(
        unique=False,
        verbose_name=_("e-mail address"),
        max_length=app_settings.EMAIL_MAX_LENGTH,
    )
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    created = models.DateTimeField(verbose_name=_("created"), default=timezone.now)
    role = models.CharField(max_length=20, choices=GroupMemberRole.ROLE_CHOICES, default='CREATOR')

    @classmethod
    def create(cls, email, inviter=None, **kwargs):
        key = get_random_string(64).lower()
        instance = cls._default_manager.create(
            email=email, key=key, inviter=inviter, **kwargs
        )
        return instance

    def key_expired(self):
        expiration_date = self.sent + datetime.timedelta(
            days=app_settings.INVITATION_EXPIRY,
        )
        return expiration_date <= timezone.now()

    def send_invitation(self, request, **kwargs):
        current_site = get_current_site(request)
        user = User.objects.get(email=self.email)
        user_my_group = GroupProfile.objects.filter(owner_user=user).first()
        if user_my_group is None:
            # apps user
            invite_url = reverse(app_settings.CONFIRMATION_URL_NAME, args=[self.key], host='apps')
        else:
            invite_url = reverse(app_settings.CONFIRMATION_URL_NAME, args=[self.key])
        invite_url = request.build_absolute_uri(invite_url)
        ctx = kwargs
        ctx.update(
            {
                "invite_url": invite_url,
                "site_name": current_site.name,
                "email": self.email,
                "key": self.key,
                "inviter": self.inviter,
            },
        )

        email_template = "group_invitations/email/email_invite"

        get_invitations_adapter().send_mail(email_template, self.email, ctx)
        self.sent = timezone.now()
        self.save()

        signals.invite_url_sent.send(
            sender=self.__class__,
            instance=self,
            invite_url_sent=invite_url,
            inviter=self.inviter,
        )

    def __str__(self):
        return f"GroupInvite: {self.email} {self.group}"

    class Meta:
        db_table = 'group_invitations'


# here for backwards compatibility, historic allauth adapter
if hasattr(settings, "ACCOUNT_ADAPTER"):
    if settings.ACCOUNT_ADAPTER == "group_invitations.models.InvitationsAdapter":
        from allauth.account.adapter import DefaultAccountAdapter
        from allauth.account.signals import user_signed_up

        class InvitationsAdapter(DefaultAccountAdapter):
            def is_open_for_signup(self, request):
                if hasattr(request, "session") and request.session.get(
                    "account_verified_email",
                ):
                    return True
                elif app_settings.INVITATION_ONLY is True:
                    # Site is ONLY open for invites
                    return False
                else:
                    # Site is open to signup
                    return True

            def get_user_signed_up_signal(self):
                return user_signed_up
