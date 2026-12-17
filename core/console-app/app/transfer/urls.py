from django.urls import path

from . import views

urlpatterns = [
    path('export/', views.export_index, name='group_export'),
    path('export/<uuid:identifier>/download', views.export_download, name='group_export_download'),
    path('import/', views.import_index, name='group_import'),
    path('import/upload', views.import_upload_start, name='group_import_upload_start'),
    path('import/<uuid:identifier>/part', views.import_upload_part, name='group_import_upload_part'),
    path('import/<uuid:identifier>/complete', views.import_upload_complete, name='group_import_upload_complete'),
    path('import/<uuid:identifier>/', views.import_detail, name='group_import_detail'),
    path('import/<uuid:identifier>/confirm', views.import_confirm, name='group_import_confirm'),
    path('import/<uuid:identifier>/cancel', views.import_cancel, name='group_import_cancel'),
    path('import/<uuid:identifier>/password_reset', views.import_send_password_reset, name='group_import_password_reset'),
]
