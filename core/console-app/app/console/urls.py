from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from console.views import *

app_name = 'console'
urlpatterns = [
    path('', dashboard.index, name='index'),
    path('change_current_group/<str:owner_user_name>', dashboard.change_current_group, name='change_current_group'),
    path('settings', dashboard.profile_settings, name='profile_settings'),
    path('account', dashboard.profile_account, name='profile_account'),
    path('group_members', dashboard.profile_group_members, name='profile_group_members'),
    path('remove_user_from_group', dashboard.remove_user_from_group, name='remove_user_from_group'),
    path('configs', dashboard.profile_configs, name='profile_configs'),
    path('chat', chat.index, name='chat_index'),
    path('chat/<uuid:identifier>', chat.index, name='chat_index_prompt'),
    path('multi_chat', chat.multi_chat, name='multi_chat'),
    path('ai_apps/', ai_app.index, name='ai_app_index'),
    path('ai_app/<uuid:identifier>', ai_app.run, name='ai_app_run'),
    path('prompts/', prompt.index, name='prompt_index'),
    path('prompt/templates', prompt.template_index, name='prompt_template'),
    path('prompt/create_from_template/<uuid:identifier>', prompt.template_copy, name='prompt_template_copy'),
    path('prompt/create', prompt.create, name='prompt_create'),
    path('prompt/<uuid:identifier>', prompt.update, name='prompt_update'),
    path('prompt/<uuid:identifier>/design', prompt.design, name='prompt_design'),
    path('prompt/<uuid:identifier>/knowledge_store', prompt.knowledge_store, name='prompt_knowledge_store'),
    path('prompt/<uuid:identifier>/examples', prompt.prompt_examples, name='prompt_examples'),
    path('prompt/<uuid:identifier>/example/create', prompt.create_prompt_example, name='create_prompt_example'),
    path('prompt/<uuid:identifier>/example/<uuid:example_identifier>', prompt.update_prompt_example, name='update_prompt_example'),
    path('prompt/<uuid:identifier>/example/<uuid:example_identifier>/delete', prompt.delete_prompt_example, name='delete_prompt_example'),
    path('prompt/<uuid:identifier>/output_parser', prompt.output_parser, name='prompt_output_parser'),
    path('prompt/<uuid:identifier>/tools', prompt.tools, name='prompt_tools'),
    path('prompt/<uuid:identifier>/tool/create/<str:tool_type>', prompt.create_tool, name='create_tool'),
    path('prompt/<uuid:identifier>/tool/<str:name>', prompt.update_tool, name='update_tool'),
    path('prompt/<uuid:identifier>/tool/<str:name>/delete', prompt.delete_tool, name='delete_tool'),
    path('prompt/<uuid:identifier>/how_to_use', prompt.how_to_use, name='prompt_how_to_use'),
    path('prompt/<uuid:identifier>/regenerate_api_key', prompt.regenerate_api_key, name='prompt_regenerate_api_key'),
    path('prompt/copy/<uuid:identifier>', prompt.copy, name='prompt_copy'),
    path('prompt/delete/<uuid:identifier>', prompt.delete, name='prompt_delete'),
    path('knowledge_stores/', knowledge.index, name='knowledge_store_index'),
    path('knowledge_store/create', knowledge.create, name='knowledge_store_create'),
    path('knowledge_store/<uuid:store_identifier>', knowledge.update, name='knowledge_store_update'),
    path('knowledge_store/<uuid:store_identifier>/delete', knowledge.delete, name='knowledge_store_delete'),
    path('knowledge_store/<uuid:store_identifier>/add_text', knowledge.add_text, name='knowledge_document_add_text'),
    path('knowledge_store/<uuid:store_identifier>/add_url', knowledge.add_url, name='knowledge_document_add_url'),
    path('knowledge_store/<uuid:store_identifier>/add_sitemap', knowledge.add_sitemap, name='knowledge_document_add_sitemap'),
    path('knowledge_store/<uuid:store_identifier>/add_csv', knowledge.add_csv, name='knowledge_document_add_csv'),
    path('knowledge_store/<uuid:store_identifier>/add_file', knowledge.add_file, name='knowledge_document_add_file'),
    path('knowledge_store/<uuid:store_identifier>/add_image_doc', knowledge.add_image_doc, name='knowledge_document_add_image_doc'),
    path('knowledge_store/<uuid:store_identifier>/regenerate_api_key', knowledge.regenerate_api_key, name='knowledge_store_regenerate_api_key'),
    path('knowledge_store/<uuid:store_identifier>/<uuid:doc_identifier>', knowledge.update_document, name='knowledge_document_update'),
    path('knowledge_store/<uuid:store_identifier>/<uuid:doc_identifier>/download', knowledge.download_document, name='knowledge_document_download'),
    path('knowledge_store/<uuid:store_identifier>/<uuid:doc_identifier>/delete', knowledge.delete_document, name='knowledge_document_delete'),
    path('knowledge_store/<uuid:store_identifier>/<uuid:doc_identifier>/batch_job', knowledge.batch_job, name='knowledge_document_batch_job'),
    path('knowledge_store/<uuid:store_identifier>/<uuid:doc_identifier>/rerun_job', knowledge.rerun_job, name='knowledge_document_rerun_job'),
    path('knowledge_store/<uuid:store_identifier>/<uuid:doc_identifier>/view', knowledge.view, name='knowledge_view'),
    path('knowledge_store/download/<uuid:store_identifier>/<uuid:doc_identifier>/<str:file_name>', knowledge.download, name='knowledge_download'),
    path('log_analytics/', analytics.index, name='log_analytics'),
    path('log_analytics/<uuid:identifier>/', analytics.index, name='log_analytics_prompt'),
    path('logs', log.index, name='log_index'),
    path('logs/download', log.download, name='log_download'),
    path('logs/<uuid:identifier>/', log.index, name='log_prompt_index'),
    path('logs/<uuid:identifier>/download', log.download, name='log_prompt_download'),
    path('logs/<uuid:identifier>/<str:generated_at>', log.detail, name='log_detail'),
    path('chat_logs/<uuid:identifier>/', log.chat_index, name='chat_log_index'),
    path('chat_logs/<uuid:identifier>/<uuid:session_id>', log.chat_detail, name='chat_log_detail'),
    path('usage/', usage.index, name='usage_index'),
    path('usage/<uuid:identifier>/', usage.index, name='usage_prompt_index'),
    path('support/', support.create, name='support_create'),
    path('api/usage.json', usage.usage_json, name='usage_json'),
    path('api/group_user_keys.json', user.group_user_keys_json, name='group_user_keys_json'),
    path('api/logs.json', log.logs_json, name='logs_json'),
    path('api/chat_logs.json', log.chat_logs_json, name='chat_logs_json'),
    path('pages/model_consumption_credits/', pages.model_consumption_credits, name='model_consumption_credits'),
    path('accounts/', include('allauth.urls')),
    path('accounts_api/', include('accounts.urls', namespace='accounts_api')),
    path('group_invitations/', include('group_invitations.urls', namespace='group_invitations')),
    path('group/', include('transfer.urls')),
]

if settings.SAAS_FEATURES_ENABLED:
    # 名前空間は付けない（saas/urls.pyのdocstring参照）。フラグOFF時はここに
    # 一切パターンが登録されず、/change_plan/等は404になる。
    # `admin/`（Django標準管理サイト、直下の`path('admin/', admin.site.urls)`）より
    # 前段に置く必要がある。`admin/users`等saas側の`admin/*`パターンは、後段だと
    # 先に`admin/`プレフィックスにマッチしてDjango管理サイト側に飲み込まれてしまう
    # （Djangoは最初にマッチしたパターンを採用するため）。
    urlpatterns += [path('', include('saas.urls'))]

urlpatterns += [
    path('admin/', admin.site.urls),
    path('__debug__/', include('debug_toolbar.urls')),
]

urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
