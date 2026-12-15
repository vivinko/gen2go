"""SaaS運営専用機能（課金・運営者管理画面）のURLパターン。

意図的に`app_name`（名前空間）を設定していない。console/urls.pyから
`path('', include('saas.urls'))`として名前空間なしでincludeし、
テンプレート（`{% url 'change_plan' %}`/`{% host_url 'change_plan' host 'console' %}`等）
やPythonコード側の`redirect('admin_user_list')`から名前空間なしのURL名で参照できるようにしている。
"""

from django.urls import path
from saas.views import charge, admin

urlpatterns = [
    path('change_plan/', charge.change_plan, name='change_plan'),
    path('admin/users', admin.admin_user_list, name='admin_user_list'),
    path('admin/group/<int:group_id>/edit', admin.admin_group_edit, name='admin_group_edit'),
    path('admin/group/<int:group_id>/usage', admin.admin_group_usage, name='admin_group_usage'),
    path('admin/group/<int:group_id>/usage/monthly', admin.admin_group_usage_monthly, name='admin_group_usage_monthly'),
]
