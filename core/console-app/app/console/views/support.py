import datetime
import logging
import smtplib

from django.conf import settings
from django.contrib import messages
from django.core.mail import EmailMessage
from django.http import Http404
from django.shortcuts import render, redirect
from django.urls import reverse

from accounts.utils import *
from ..models import *
from ..forms import *
from ..consts import *
from ..utils import *

logger = logging.getLogger('gen2go')

def create(request):
    # メールで届けるため、SMTP_SERVERが未設定なら画面ごと出さない
    if not settings.SUPPORT_FORM_ENABLED:
        raise Http404
    current_group = get_current_group(request)
    group_profile = GroupProfile.objects.filter(group_id = current_group.pk).first()
    if request.method == 'POST':
        form = SupportForm(request.POST)
        if form.is_valid():
            content = f'''サポートリクエストがありました。

【お名前】
{form.cleaned_data['name']}

【会社名】
{form.cleaned_data['company_name']}

【メールアドレス】
{form.cleaned_data['email']}

【グループ】
{current_group.name}

【ユーザーID】
{request.user.pk}

【お問い合わせ内容】
{form.cleaned_data['content']}

【お問い合わせ日時】
{datetime.datetime.now().strftime('%Y/%m/%d %H:%M:%S')}
'''
            to_addresses = [addr.strip() for addr in settings.SUPPORT_EMAIL_TO.split(',') if addr.strip()]
            if group_profile and group_profile.reseller and group_profile.reseller.email:
                to_addresses.append(group_profile.reseller.email)
            if not to_addresses:
                to_addresses = [settings.DEFAULT_FROM_EMAIL]
            # 重複を除く（順序は保つ）
            to_addresses = list(dict.fromkeys(to_addresses))

            email = EmailMessage(
                subject=f'【{settings.APP_NAME} Support】サポートリクエストがありました',
                body=content,
                from_email=settings.SUPPORT_EMAIL_FROM,
                to=to_addresses,
                reply_to=[form.cleaned_data['email']],
            )
            try:
                email.send(fail_silently=False)
                messages.success(request, 'お問い合わせありがとうございます。サポート担当者が確認し、お返事させていただきます。')
            except (smtplib.SMTPException, OSError) as e:
                logger.error('Failed to send support request email: %s', e)
                messages.error(request, 'メールの送信に失敗しました。管理者にお問い合わせください。')
            return redirect(reverse('support_create'))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = SupportForm(initial={
            'user_id': request.user.pk,
            'group_id': get_current_group(request).pk,
            'name': '%s %s' % (request.user.last_name, request.user.first_name),
            'company_name': group_profile.company_name,
            'email': request.user.email,
        })
    return render(request, 'console/support_create.html', {
        'form': form,
    })
