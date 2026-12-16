from django import forms
from django.contrib import admin
from .models import *
from .ai_model_options import HELP_TEXT as AI_MODEL_OPTIONS_HELP_TEXT, validate_options
from guardian.admin import GuardedModelAdmin

class PromptAdmin(GuardedModelAdmin):
    list_display = ('id', 'group', 'name', 'identifier', 'use_model', 'created_at')

class KnowledgeStoreAdmin(GuardedModelAdmin):
    list_display = ('id', 'group', 'name', 'created_at')

class KnowledgeDocumentAdmin(GuardedModelAdmin):
    list_display = ('id', 'knowledge_store', 'source_type', 'source', 'created_at')

class ProfileAdmin(GuardedModelAdmin):
    list_display = ('id', 'user_id', 'last_name', 'first_name')

class GroupProfileAdmin(GuardedModelAdmin):
    list_display = ('id', 'name', 'owner_user', 'charge_plan')

class GroupMemberRoleAdmin(GuardedModelAdmin):
    list_display = ('id', 'group', 'user', 'role')

class ConfigAdmin(GuardedModelAdmin):
    list_display = ('id', 'group_id', 'config_key', 'config_value')

class AIModelAdminForm(forms.ModelForm):
    class Meta:
        model = AIModel
        fields = '__all__'
        help_texts = {'options': AI_MODEL_OPTIONS_HELP_TEXT}

    def clean_options(self):
        options = self.cleaned_data.get('options', '')
        errors = validate_options(options)
        if errors:
            raise forms.ValidationError(errors)
        return options

class AIModelAdmin(GuardedModelAdmin):
    form = AIModelAdminForm
    list_display = ('id', 'name', 'enabled', 'sort_order', 'ai_model_type', 'ai_model_class', 'ai_model_name', 'consumption_credits', 'consumption_credits_ft', 'input_token_price', 'output_token_price')

class SearchEnginAdmin(GuardedModelAdmin):
    list_display = ('id', 'name', 'enabled', 'sort_order', 'consumption_credits')

class ResellerAdmin(GuardedModelAdmin):
    list_display = ('id', 'name', 'code', 'email')

admin.site.register(Prompt, PromptAdmin)
admin.site.register(KnowledgeStore, KnowledgeStoreAdmin)
admin.site.register(KnowledgeDocument, KnowledgeDocumentAdmin)
admin.site.register(Profile, ProfileAdmin)
admin.site.register(GroupProfile, GroupProfileAdmin)
admin.site.register(GroupMemberRole, GroupMemberRoleAdmin)
admin.site.register(Config, ConfigAdmin)
admin.site.register(AIModel, AIModelAdmin)
admin.site.register(SearchEngine, SearchEnginAdmin)
admin.site.register(Reseller, ResellerAdmin)
