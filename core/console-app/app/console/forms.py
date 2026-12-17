from django.conf import settings
from django import forms
from django.forms.models import BaseInlineFormSet
from django.core.validators import FileExtensionValidator
from django.core.exceptions import ValidationError
from django.db.models import Q
from guardian.shortcuts import get_objects_for_group
from django_ace import AceWidget
from .models import *
from .widgets import *
from .consts import *
from core.middleware.request import get_current_request
import json
from croniter import croniter

class PromptForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        self.group = kwargs.pop('group', None)
        super().__init__(*args, **kwargs)
        self.fields['identifier'].widget.attrs.update({
            'readonly': 'readonly',
        })
        self.fields['temperature'].widget.attrs.update({
            'min': 0.0,
            'max': 1.0,
            'step': 0.1,
        })
        ai_model_queryset = AIModel.objects.filter(ai_model_type=AIModel.MODEL_TYPE_LLM).filter(enabled=True).order_by('sort_order', 'name').all()
        request = get_current_request()
        if request.user.is_superuser:
            ai_model_queryset = AIModel.objects.filter(ai_model_type=AIModel.MODEL_TYPE_LLM).order_by('sort_order', 'name').all()
        self.fields['use_model'] = forms.ModelChoiceField(
            queryset=ai_model_queryset,
            label='使用モデル',
            help_text='トライアルプランでは★が付いているモデルのみ使用できます' if settings.SAAS_FEATURES_ENABLED else '',
            widget=forms.Select(attrs={'class': 'form-select'}))
        self.fields['system_message'].widget.attrs.update({
            'rows': 20,
        })
        self.fields['description'].widget.attrs.update({
            'rows': 5,
        })
        self.fields['is_template'] = forms.BooleanField(
            label='テンプレート',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='テンプレートとして使用する')
        )

        # テンプレートは全グループの「テンプレートから作成」に表示されるので、管理者だけが設定できる
        if not request.user.is_superuser:
            del self.fields['is_template']
        group_profile = GroupProfile.objects.filter(group=self.group).first()
        if group_profile.effective_charge_plan not in ['OWNER', 'PAID_BUSINESS', 'CUSTOM']:
            del self.fields['custom_model_name']

        for field_name, field in self.fields.items():
            if field_name not in ['use_model', 'use_chat']:
                field.widget.attrs.update({
                    'class': 'form-control',
                })

    class Meta:
        model = Prompt
        fields = ('name', 'identifier', 'system_message', 'use_model', 'custom_model_name', 'temperature', 'max_tokens', 'is_template', 'description',)


class PromptKnowledgeStoreForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        self.group = kwargs.pop('group', None)
        super().__init__(*args, **kwargs)
        self.fields['knowledge_store'] = forms.ModelChoiceField(
            queryset=KnowledgeStore.objects.filter(group=self.group).all(),
            required=False,
            empty_label='（使用しない）',
            label='ナレッジストア',
            widget=forms.Select(attrs={'class': 'form-select'}))
        group_profile = GroupProfile.objects.filter(group=self.group).first()
        search_engine_queryset = SearchEngine.objects.filter(enabled=True).order_by('sort_order').all()
        if group_profile.effective_charge_plan not in ['OWNER']:
            search_engine_queryset = SearchEngine.objects.filter(enabled=True, consumption_credits=0).order_by('sort_order').all()
        self.fields['search_engine'] = forms.ModelChoiceField(
            queryset=search_engine_queryset,
            required=False,
            empty_label='（使用しない）',
            label='検索エンジン',
            help_text='LLM組み込みはOpenAIとAnthropicの対応モデルのみ使用できます',
            widget=forms.Select(attrs={'class': 'form-select'}))
        self.fields['use_hybrid_search'] = forms.BooleanField(
            label='ハイブリッドサーチ（ベクトル検索とテキスト検索の組み合わせ）',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='ハイブリッドサーチを使用する')
        )
        self.fields['condense_query'] = forms.BooleanField(
            label='会話履歴の要約',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='会話履歴を要約する')
        )
        self.fields['session_rag_mode'] = forms.ChoiceField(
            choices=SESSION_RAG_MODE,
            label='チャット時のナレッジストア検索モード',
            widget=forms.Select(attrs={'class': 'form-select'})
        )
        # if group_profile.charge_plan not in ['OWNER']:
        #     del self.fields['search_engine']
        for field_name, field in self.fields.items():
            if field_name not in ['knowledge_store', 'use_hybrid_search', 'condense_query', 'search_engine', 'session_rag_mode']:
                field.widget.attrs.update({
                    'class': 'form-control',
                })

    class Meta:
        model = Prompt
        fields = ('knowledge_store', 'top_k', 'reranker_top_n', 'search_engine', 'session_rag_mode', 'history_window', 'condense_query', 'use_hybrid_search',)


class PromptUseExamplesForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['use_examples'] = forms.BooleanField(
            label='',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='サンプル文例を使用して文章を生成する')
        )

    class Meta:
        model = Prompt
        fields = ('use_examples',)


class PromptExampleForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['enabled'] = forms.BooleanField(
            label='有効／無効',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='このサンプル文例を使用する')
        )
        for field_name, field in self.fields.items():
            if field_name not in ['enabled']:
                field.widget.attrs.update({
                    'class': 'form-control',
                })
    
    class Meta:
        model = PromptExample
        fields = ('question', 'answer', 'enabled',)


class PromptOutputParserForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['json_output'] = forms.BooleanField(
            label='',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='JSON形式で出力する')
        )
        self.fields['json_list_output'] = forms.BooleanField(
            label='',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='JSON出力時にリストにする')
        )
        self.fields['json_edit'] = forms.BooleanField(
            label='',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='出力パラメータをテキストエディタで編集する')
        )
        self.fields['json_content'] = forms.CharField(
            label='',
            required=False,
            widget=forms.Textarea(attrs={
                'rows': 3,
                'class': 'form-control',
            })
        )

    class Meta:
        model = Prompt
        fields = ('json_output', 'json_list_output',)


class PromptDesignForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # アイコン初期値を用途に応じて決定
        if self.instance and self.instance.app_icon:
            icon_initial = self.instance.app_icon
        elif self.instance and getattr(self.instance, 'use_ai_app', None):
            icon_initial = 'box'
        elif self.instance and getattr(self.instance, 'use_chat', None):
            icon_initial = 'message-circle'
        else:
            icon_initial = 'zap'

        self.fields['app_icon'] = forms.CharField(
            label='アイコン',
            required=False,
            initial=icon_initial,
            widget=forms.TextInput(attrs={
                'class': 'form-control app-icon-select',
                'placeholder': 'icon name (例: box)',
                'autocomplete': 'off',
            }),
        )
        color_attrs = {
            'type': 'color',
            'class': 'form-control form-control-color',
            'style': 'height: 3rem; padding: 0.2rem;',
        }
        # デフォルト値をデータ属性に付与し、テンプレート側でリセットに使用する
        default_icon_color = Prompt._meta.get_field('app_icon_color').default or '#4b5563'
        default_bg_color = Prompt._meta.get_field('app_bg_color').default or '#f8fafc'
        icon_color_attrs = color_attrs.copy()
        bg_color_attrs = color_attrs.copy()
        icon_color_attrs['data-default'] = default_icon_color
        bg_color_attrs['data-default'] = default_bg_color
        self.fields['app_icon_color'].widget = forms.TextInput(attrs=icon_color_attrs)
        self.fields['app_bg_color'].widget = forms.TextInput(attrs=bg_color_attrs)

    class Meta:
        model = Prompt
        fields = ('app_icon', 'app_icon_color', 'app_bg_color',)


class PromptOutputParamForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            if field_name not in ['required']:
                field.widget.attrs.update({
                    'class': 'form-control',
                })

    class Meta:
        model = OutputParam
        fields = ('param_key', 'param_value', 'required', 'description',)


class PromptHowToUseForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        prompt: Prompt = kwargs.get('instance')
        self.fields['use_chat'] = forms.BooleanField(
            label='ナレッジチャット',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='ナレッジチャットとして使用する')
        )
        self.fields['use_auto_suggest'] = forms.BooleanField(
            label='オートサジェスト',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='AIで関連質問を提案する')
        )
        self.fields['use_chat_analytics'] = forms.BooleanField(
            label='チャット分析',
            help_text='トライアルプランでは使用できません。（別途クレジットを消費します）' if settings.SAAS_FEATURES_ENABLED else '分析にLLMを使うため、その料金が別途かかります。',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='チャット分析を有効にする')
        )
        use_ai_app = list(USE_AI_APP)
        self.fields['auto_suggest_prompt'].widget.attrs.update({
            'rows': 2,
            'placeholder': 'ユーザーが次に質問するべき内容を提案してください。',
        })
        image_model_queryset = AIModel.objects.filter(ai_model_type=AIModel.MODEL_TYPE_IMAGE).filter(enabled=True).order_by('sort_order', 'name').all()
        request = get_current_request()
        if request.user.is_superuser:
            image_model_queryset = AIModel.objects.filter(ai_model_type=AIModel.MODEL_TYPE_IMAGE).order_by('sort_order', 'name').all()
        self.fields['use_image_model'] = forms.ModelChoiceField(
            queryset=image_model_queryset,
            label='使用モデル（画像生成）',
            help_text='ナレッジチャット内で画像生成を使用する場合のモデルを指定します。',
            required=False,
            widget=forms.Select(attrs={'class': 'form-select'}))
        self.fields['use_ai_app'] = forms.ChoiceField(
            choices=use_ai_app,
            label='AIアプリとして使用する',
            required=False,
            widget=forms.Select(attrs={'class': 'form-select'})
        )
        self.fields['initial_message'].widget.attrs.update({
            'rows': 1,
        })
        self.fields['allow_origins'].help_text = '複数のオリジンをセットする場合は1行ごとに1つのオリジンにしてください。'
        self.fields['allow_origins'].widget.attrs.update({
            'rows': 5,
        })
        for field_name, field in self.fields.items():
            if field_name not in ['use_image_model', 'use_ai_app']:
                field.widget.attrs.update({
                    'class': 'form-control',
                })

    class Meta:
        model = Prompt
        fields = ('use_chat', 'use_auto_suggest', 'auto_suggest_prompt', 'use_chat_analytics', 'use_image_model', 'use_ai_app', 'initial_message', 'allow_origins',)


class PromptToolForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['use_rag_tool'] = forms.BooleanField(
            label='',
            required=False,
            widget=BootstrapCheckWidget(attrs={'id': 'id_use_rag_tool'}, label='ナレッジストアをツールとして使用する', tooltip='他にツールを登録している場合はONにすることをお勧めします。（エージェントが必要と判断したタイミングでナレッジストアを使用します）'),
        )
        self.fields['force_rag_tool_use'] = forms.BooleanField(
            label='',
            required=False,
            widget=BootstrapCheckWidget(attrs={'id': 'id_force_rag_tool_use'}, label='ナレッジストアを必ず使用する', tooltip='AIがナレッジストアを使用するように強制します。'),
        )
        self.fields['use_data_agent'] = forms.BooleanField(
            label='',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='CSVデータ／Excelデータをアップロードした場合にデータ分析を行う', tooltip='Excelファイルをデータ分析で使用する場合は最初のシートのみが使用されます。OFFの場合はプロンプトの一部として使用されます（Excelファイルのすべてのシートが使用されます）。')
        )

    def clean(self):
        cleaned_data = super().clean()
        if not cleaned_data.get('use_rag_tool'):
            cleaned_data['force_rag_tool_use'] = False
        return cleaned_data

    class Meta:
        model = Prompt
        fields = ('use_rag_tool', 'force_rag_tool_use', 'use_data_agent',)


class ToolForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['tool_type'].widget.attrs.update({
            'readonly': 'readonly',
        })
        self.fields['enabled'] = forms.BooleanField(
            label='有効／無効',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='このツールを使用する')
        )
        self.fields['force_tool_use'] = forms.BooleanField(
            label='このツールを必ず使用する',
            required=False,
            widget=BootstrapCheckWidget(attrs={}, label='AIがこのツールを使用するように強制する')
        )
        self.fields['description'].widget.attrs.update({
            'rows': 5,
        })
        self.fields['prompt'].widget = forms.HiddenInput()

        if self.instance.pk:
            tool_type = self.instance.tool_type
            prompt = self.instance.prompt
        else:
            tool_type = self['tool_type'].value()
            prompt_id = self['prompt'].value()
            prompt = Prompt.objects.get(pk=int(prompt_id))
        #print('tool_type', tool_type)
        #print('prompt', prompt)

        if tool_type == 'api':
            self.fields['api_method'] = forms.ChoiceField(
                choices=(('GET', 'GET'), ('POST', 'POST'), ('PUT', 'PUT'), ('DELETE', 'DELETE'),),
                label='HTTPメソッド',
                widget=forms.Select(attrs={'class': 'form-select'}),
            )
            self.fields.pop('invoke_prompt')
            self.fields.pop('exec_code')
            self.fields['api_url'].required = True
            self.fields['api_method'].required = True
        elif tool_type == 'invoke_prompt':
            self.fields.pop('api_url')
            self.fields.pop('api_method')
            self.fields.pop('exec_code')
            self.fields['invoke_prompt'] = forms.ModelChoiceField(
                queryset=Prompt.objects.filter(group=prompt.group).filter(~Q(pk=prompt.pk)).all(),
                required=True,
                label='実行するプロンプト',
                widget=forms.Select(attrs={'class': 'form-select'}))
        elif tool_type == 'forward_prompt':
            self.fields.pop('api_url')
            self.fields.pop('api_method')
            self.fields.pop('exec_code')
            self.fields['description'] = forms.CharField(
                label='転送先のプロンプトに生成結果を引き渡す際の説明',
                widget=forms.Textarea({
                    'rows': 5,
                })
            )
            self.fields['invoke_prompt'] = forms.ModelChoiceField(
                queryset=Prompt.objects.filter(group=prompt.group).filter(~Q(pk=prompt.pk)).all(),
                required=True,
                label='次に実行するプロンプト',
                widget=forms.Select(attrs={'class': 'form-select'}))
        elif tool_type == 'exec_code':
            self.fields.pop('api_url')
            self.fields.pop('api_method')
            self.fields.pop('invoke_prompt')
            self.fields['exec_code'].widget = AceWidget(mode='python', width='100%', height='500px')
        elif tool_type == 'mcp_client':
            self.fields.pop('description')
            self.fields['api_method'] = forms.ChoiceField(
                choices=(('streamable_http', 'Streamable HTTP'), ('http', 'HTTP'), ('sse', 'SSE'), ('websocket', 'WebSocket'),),
                label='トランスポート',
                widget=forms.Select(attrs={'class': 'form-select'}),
            )
            self.fields.pop('invoke_prompt')
            self.fields.pop('exec_code')
            self.fields.pop('force_tool_use')

        for field_name, field in self.fields.items():
            if field_name not in ['enabled', 'api_method', 'invoke_prompt', 'exec_code']:
                field.widget.attrs.update({
                    'class': 'form-control',
                })
            if field_name in ['api_method', 'invoke_prompt']:
                field.widget.attrs.update({
                    'class': 'form-select',
                })                
    
    def clean_name(self):
        name = self.cleaned_data['name']
        count = 0
        if self.instance.pk:
            prompt = self.instance.prompt
            count = Tool.objects.filter(prompt=prompt).filter(name=name).filter(~Q(pk=self.instance.pk)).count()
        else:
            prompt = self['prompt'].value()
            count = Tool.objects.filter(prompt=prompt).filter(name=name).count()
        if count > 0:
            raise ValidationError('重複する名前は指定できません。', code='duplicate_name')
        return name

    class Meta:
        model = Tool
        fields = ('name', 'description', 'enabled', 'force_tool_use', 'tool_type', 'api_url', 'api_method', 'invoke_prompt', 'exec_code', 'prompt')


class ToolParamForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            field.widget.attrs.update({
                'class': 'form-control',
            })

    class Meta:
        model = ToolParam
        fields = ('param_key', 'param_value', 'description',)


class McpClientToolParamForm(forms.Form):
    FIELD_TYPE_MAP = {
        'integer': forms.IntegerField,
        'char': forms.CharField,
    }

    WIDGET_TYPE_MAP = {
        'textarea': forms.Textarea,
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._json_object_fields = []
        for config in MCP_CLIENT_PARAM_CONFIG:
            field_kwargs = config.get('kwargs', {}).copy()
            if 'label' in config:
                field_kwargs.setdefault('label', config['label'])
            if 'help_text' in config:
                field_kwargs.setdefault('help_text', config['help_text'])
            widget_conf = config.get('widget')
            if widget_conf:
                widget_type = widget_conf.get('type')
                widget_attrs = widget_conf.get('attrs', {})
                widget_class = self.WIDGET_TYPE_MAP.get(widget_type)
                if widget_class:
                    field_kwargs['widget'] = widget_class(attrs=widget_attrs)
            field_type = config.get('field_type')
            field_class = self.FIELD_TYPE_MAP.get(field_type)
            if not field_class:
                raise ValueError(f'Unsupported field type: {field_type}')
            field = field_class(**field_kwargs)
            self.fields[config['key']] = field
            if config['key'] in MCP_CLIENT_JSON_FIELDS:
                self._json_object_fields.append(config['key'])
        for field_name, field in self.fields.items():
            css_class = field.widget.attrs.get('class', '')
            field.widget.attrs['class'] = (' '.join(filter(None, [css_class, 'form-control']))).strip()

    def clean(self):
        cleaned_data = super().clean()
        for field_name in getattr(self, '_json_object_fields', []):
            value = cleaned_data.get(field_name)
            if not value:
                cleaned_data[field_name] = ''
                continue
            try:
                parsed = json.loads(value)
            except json.JSONDecodeError:
                self.add_error(field_name, '有効なJSON形式で入力してください。')
                continue
            if not isinstance(parsed, dict):
                self.add_error(field_name, 'オブジェクト形式（キーと値の組み合わせ）で指定してください。')
                continue
            cleaned_data[field_name] = json.dumps(parsed, ensure_ascii=False)
        return cleaned_data


class KnowledgeStoreForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['identifier'].widget.attrs.update({
            'readonly': 'readonly',
        })
        self.fields['status'].widget.attrs.update({
            'readonly': 'readonly',
        })
        self.fields['embedding_model'] = forms.ModelChoiceField(
            queryset=AIModel.objects.filter(ai_model_type=AIModel.MODEL_TYPE_EMBEDDING).filter(enabled=True).order_by('sort_order').all(),
            empty_label=None,
            label='埋め込み用モデル',
            widget=forms.Select(attrs={'class': 'form-select'})
        )
        group = self.initial.get('group', None) or self.instance.group
        self.fields['metadata_filter_mode'] = forms.ChoiceField(
            choices=METADATA_FILTER_MODE,
            label='メタデータフィルターモード',
            widget=forms.Select(attrs={'class': 'form-select'})
        )
        self.fields['image_recognize_prompt'] = forms.ModelChoiceField(
            queryset=Prompt.objects.filter(group=group).filter(use_model__support_image=True).all(),
            empty_label='（使用しない）',
            label='画像認識用プロンプト',
            required=False,
            widget=forms.Select(attrs={'class': 'form-select'})
        )
        if self.instance.pk is not None:
            self.fields['embedding_model'].widget.attrs.update({
                'disabled': 'disabled',
            })
        self.fields['description'].widget.attrs.update({
            'rows': 3,
        })
        for field_name, field in self.fields.items():
            if field_name not in ['embedding_model', 'metadata_filter_mode', 'image_recognize_prompt']:
                field.widget.attrs.update({
                    'class': 'form-control',
                })

    class Meta:
        model = KnowledgeStore
        fields = ('name', 'identifier', 'status', 'embedding_model', 'alpha', 'sparse_top_k', 'similarity_cutoff', 'metadata_filter_mode', 'image_recognize_prompt', 'description')


class KnowledgeDocumentForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['source_type'].widget.attrs.update({
            'readonly': 'readonly',
        })
        self.fields['identifier'].widget.attrs.update({
            'readonly': 'readonly',
        })
        # identifier は自動採番/自動設定されるため、フォーム上の必須チェックを外す
        self.fields['identifier'].required = False
        # readonly だけだとPOST値が送られるため、編集不可にしたい場合は disabled も付与
        self.fields['identifier'].disabled = True
        self.fields['status'].widget.attrs.update({
            'readonly': 'readonly',
        })
        self.fields['text_source'].widget.attrs.update({
            'rows': 20,
        })
        self.fields['indexer_last_error'].widget.attrs.update({
            'readonly': 'readonly',
            'rows': 1,
        })
        if self.initial.get('source_type', '') == 'SITEMAP' or self.instance.source_type == 'SITEMAP':
            self.fields['source'] = forms.URLField(
                label='サイトマップURL',
                required=True,
            )
        for field_name, field in self.fields.items():
            field.widget.attrs.update({
                'class': 'form-control',
            })

        if self.instance.source_type == 'CSV':
            self.fields['file'] = forms.FileField(
                label='更新するCSVファイル',
                help_text='1つのCSVファイルをアップロードできます。',
                required=True,
                validators=[FileExtensionValidator(['csv',])],
                widget=forms.ClearableFileInput()
            )
        elif self.instance.source_type == 'FILE':
            self.fields['file'] = forms.FileField(
                label='更新するファイル',
                help_text='1つのファイルをアップロードできます。（PDF, DOCX, PPTXに対応）',
                required=True,
                validators=[FileExtensionValidator(['pdf', 'docx', 'pptx',])],
                widget=forms.ClearableFileInput()
            )
        elif self.instance.source_type == 'IMAGE_DOC':
            self.fields['file'] = forms.FileField(
                label='更新するファイル',
                help_text='1つのファイルをアップロードできます。（PDFに対応）',
                required=True,
                validators=[FileExtensionValidator(['pdf',])],
                widget=forms.ClearableFileInput()
            )

    class Meta:
        model = KnowledgeDocument
        fields = ('source_type', 'status', 'source', 'identifier', 'text_source', 'indexer_last_error')


class KnowledgeDocumentUrlForm(forms.Form):
    urls = forms.CharField(
        label='URL',
        help_text='複数のURLをセットする場合は1行ごとに1つのURLにしてください。',
        required=True,
        widget=forms.Textarea({
            'class': 'form-control',
        })
    )


class KnowledgeDocumentFileForm(forms.Form):
    file = forms.FileField(
        required=True,
        widget=forms.ClearableFileInput(),
    )
    source_type = forms.CharField(
        widget=forms.HiddenInput(),
    )
    status = forms.CharField(
        widget=forms.HiddenInput(),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        source_type = None
        if hasattr(self, 'instance'):
            source_type = self.instance.source_type
        elif hasattr(self, 'initial') and 'source_type' in self.initial:
            source_type = self.initial['source_type']
        elif hasattr(self, 'data') and 'source_type' in self.data:
            source_type = self.data['source_type'][0] if type(self.data['source_type']) == list else self.data['source_type']
        if source_type == 'CSV':
            self.fields['file'].label = 'CSVファイル'
            self.fields['file'].help_text = '複数のCSVファイルをアップロードできます。'
            self.fields['file'].validators = [FileExtensionValidator(['csv',])]
        elif source_type == 'FILE':
            self.fields['file'].label = 'ファイル'
            self.fields['file'].help_text = '複数のファイルをアップロードできます。（PDF, DOCX, PPTXに対応）'
            self.fields['file'].validators = [FileExtensionValidator(['pdf', 'docx', 'pptx',])]
        elif source_type == 'IMAGE_DOC':
            self.fields['file'].label = 'ファイル（画像認識）'
            self.fields['file'].help_text = '画像として認識させるファイルをアップロードできます。（PDFに対応）'
            self.fields['file'].validators = [FileExtensionValidator(['pdf',])]


class ProfileForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field_name, field in self.fields.items():
            field.widget.attrs.update({
                'class': 'form-control',
            })
        
    class Meta:
        model = Profile
        fields = ('last_name', 'first_name')


class GroupProfileForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['prefecture'] = forms.ChoiceField(choices=PREFECTURES,  label='都道府県', widget=forms.Select(attrs={'class': 'form-select'}))
        for field_name, field in self.fields.items():
            if field_name != 'prefecture':
                field.widget.attrs.update({
                    'class': 'form-control',
                })
    
    class Meta:
        model = GroupProfile
        fields = ('company_name', 'postal_code', 'prefecture', 'address_1', 'address_2', 'phone')


class GroupMemberInviteForm(forms.Form):
    invitation_user_email = forms.EmailField(
        required=True,
        label='招待するユーザーのメールアドレス',
        widget=forms.EmailInput({
            'class': 'form-control',
        })
    )
    invitation_user_role = forms.ChoiceField(
        choices=GroupMemberRole.ROLE_CHOICES,
        required=True,
        label='権限',
    )
    invitation_user_role.widget.attrs.update({
        'class': 'form-select',
    })


class GroupMemberForm(forms.Form):
    id = forms.IntegerField(widget=forms.widgets.HiddenInput())
    type = forms.CharField(widget=forms.widgets.HiddenInput())
    name = forms.CharField(widget=forms.widgets.HiddenInput(), required=False)
    email = forms.CharField(widget=forms.widgets.HiddenInput(), required=False)
    role = forms.ChoiceField(choices=GroupMemberRole.ROLE_CHOICES, required=False)
    role.widget.attrs.update({
        'class': 'form-select',
    })


class CharFieldBoolean(forms.CharField):
    def to_python(self, value):
        if value in ('True', 'true', '1', 'on'):
            return '1'
        else:
            return '0'


class GroupInlineFormSet(BaseInlineFormSet):
    def __init__(self, *args, **kwargs):
        self.group = kwargs.pop('group', None)
        super().__init__(*args, **kwargs)

    def _construct_form(self, i, **kwargs):
        kwargs['group'] = self.group
        return super()._construct_form(i, **kwargs)
 

class ConfigForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        self.group = kwargs.pop('group', None)
        super().__init__(*args, **kwargs)
        item = CONFIG_ITEMS.get(self.instance.config_key)
        if item['type'] == 'checkbox':
            self.fields['config_value'] = CharFieldBoolean(widget=FormCheckInputWidget(attrs={}, label=item['label']))
        elif item['type'] == 'select':
            choices = []
            if item['choices'] == 'my_chat_prompt':
                object_list = get_objects_for_group(self.group, 'console.view_prompt')
                for prompt in object_list:
                    if prompt.use_chat:
                        choices.append((str(prompt.identifier), prompt.name))
            elif item['choices'] == 'my_image_prompt':
                object_list = get_objects_for_group(self.group, 'console.view_prompt')
                for prompt in object_list:
                    if prompt.use_model.support_image:
                        choices.append((str(prompt.identifier), prompt.name))
            self.fields['config_value'].widget = FormSelectWidget(attrs={}, label=item['label'], choices=choices)
        elif item['type'] == 'number':
            self.fields['config_value'].widget = FormNumberInputWidget(attrs={}, label=item['label'])
        else:
            self.fields['config_value'].widget = FormTextInputWidget(attrs={}, label=item['label'])
    
    class Meta:
        model = Config
        fields = ('config_key', 'config_value')


class SupportForm(forms.Form):
    name = forms.CharField(label='お名前', max_length=100, required=True, widget=forms.widgets.TextInput({'class': 'form-control'}))
    company_name = forms.CharField(label='会社名', max_length=100, required=False, widget=forms.widgets.TextInput({'class': 'form-control'}))
    email = forms.EmailField(label='メールアドレス', max_length=100, required=True, widget=forms.widgets.EmailInput({'class': 'form-control'}))
    content = forms.CharField(label='お問い合わせ内容', required=True, widget=forms.widgets.Textarea({'rows': 10, 'class': 'form-control'}))


class BatchJobForm(forms.Form):
    """
    ユーザーにはスケジュール頻度と時刻だけ選ばせ、cron はサーバーで生成する。
    """

    FREQUENCY_CHOICES = (
        ('daily', '毎日'),
        ('weekly', '毎週'),
        ('monthly', '毎月'),
    )
    WEEKDAY_CHOICES = (
        ('', '選択してください'),
        ('MON', '月曜日'),
        ('TUE', '火曜日'),
        ('WED', '水曜日'),
        ('THU', '木曜日'),
        ('FRI', '金曜日'),
        ('SAT', '土曜日'),
        ('SUN', '日曜日'),
    )

    frequency = forms.ChoiceField(choices=FREQUENCY_CHOICES, label='実行頻度')
    time_hour = forms.ChoiceField(
        choices=[(str(i), f'{i:02d}') for i in range(0, 24)],
        label='時',
        initial='02',
    )
    time_minute = forms.ChoiceField(
        choices=[(str(i), f'{i:02d}') for i in range(0, 60, 5)],
        label='分',
        initial='00',
    )
    weekday = forms.ChoiceField(choices=WEEKDAY_CHOICES, required=False, label='曜日（毎週）')
    month_day = forms.ChoiceField(
        choices=[('', '選択してください')] + [(str(i), f'{i}日') for i in range(1, 32)],
        required=False,
        label='日（毎月）',
    )
    enabled = forms.BooleanField(required=False, initial=False, label='有効')

    def __init__(self, *args, **kwargs):
        allowed_frequencies = kwargs.pop('allowed_frequencies', None)
        super().__init__(*args, **kwargs)
        # プラン制約による選択肢絞り込み
        if allowed_frequencies:
            self.fields['frequency'].choices = [
                (k, v) for k, v in self.FREQUENCY_CHOICES if k in allowed_frequencies
            ]
        for name, field in self.fields.items():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.update({'class': 'form-check-input'})
            elif isinstance(field, forms.ChoiceField):
                field.widget.attrs.update({'class': 'form-select'})
            else:
                field.widget.attrs.update({'class': 'form-control'})

    def clean(self):
        cleaned = super().clean()
        freq = cleaned.get('frequency')
        hour = cleaned.get('time_hour')
        minute = cleaned.get('time_minute')
        weekday = cleaned.get('weekday')
        month_day = cleaned.get('month_day')

        if freq == 'weekly' and not weekday:
            self.add_error('weekday', '曜日を選択してください')
        if freq == 'monthly':
            if not month_day:
                self.add_error('month_day', '日付を選択してください')
            elif int(month_day) > 28:
                # 29,30,31 は月により実行されない可能性があることを警告
                self.add_error('month_day', '29日以降は月により実行されない場合があります')

        # cron生成（5フィールド）
        try:
            m = int(minute)
            h = int(hour)
        except (TypeError, ValueError):
            self.add_error(None, '時刻を正しく指定してください')
            return cleaned

        if freq == 'daily':
            expr = f'{m} {h} * * *'
        elif freq == 'weekly':
            expr = f'{m} {h} * * {weekday}'
        elif freq == 'monthly':
            expr = f'{m} {h} {month_day} * *'
        else:
            expr = ''
            self.add_error('frequency', '頻度を選択してください')

        if expr:
            try:
                croniter(expr)
            except Exception:
                self.add_error(None, f'invalid expression "{expr}"')
            cleaned['cron'] = expr
        return cleaned
