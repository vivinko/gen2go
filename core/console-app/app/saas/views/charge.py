"""料金プランの表示（SaaS機能）。

プランの申し込み・変更は問い合わせで受け付け、運営者が管理画面
（saas/views/admin.py: admin_group_edit の「請求プラン」）でグループの請求プランを切り替える。
この画面は料金プランと現在のプランを表示するだけ。
"""

import os

from django.core.exceptions import PermissionDenied
from django.shortcuts import render

from accounts.utils import get_current_group
from console.models import GroupProfile


def change_plan(request):
    group_profile = GroupProfile.objects.filter(group=get_current_group(request)).first()
    if group_profile is None:
        raise FileNotFoundError
    if group_profile.owner_user != request.user:
        raise PermissionDenied
    return render(request, 'saas/change_plan.html', {
        'group_profile': group_profile,
        'KNOWLEDGE_CHAT_NO_CHARGE_PLAN': os.environ.get('KNOWLEDGE_CHAT_NO_CHARGE_PLAN'),
    })
