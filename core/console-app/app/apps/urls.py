from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from .views import dashboard as apps_dashboard
from console.views import dashboard as console_dashboard, chat, ai_app, log

app_name = 'apps'
urlpatterns = [
    path('', apps_dashboard.index, name='index'),
    path('ai_app/<uuid:identifier>', ai_app.run, name='ai_app_run'),
    path('change_current_group/<str:owner_user_name>', console_dashboard.change_current_group, name='change_current_group'),
    path('settings', console_dashboard.profile_settings, name='profile_settings'),
    path('user_configs', apps_dashboard.user_configs, name='user_configs'),
    path('chat', chat.index, name='chat_index'),
    path('chat/<uuid:identifier>', chat.index, name='chat_index_prompt'),
    path('multi_chat', chat.multi_chat, name='multi_chat'),
    path('chat_logs/<uuid:identifier>/', log.chat_index, name='chat_log_index'),
    path('chat_logs/<uuid:identifier>/<uuid:session_id>', log.chat_detail, name='chat_log_detail'),
    path('accounts/', include('allauth.urls')),
    path('group_invitations/', include('group_invitations.urls', namespace='group_invitations')),
    path('__debug__/', include('debug_toolbar.urls')),
]

urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
