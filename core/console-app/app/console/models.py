from django.db import models
from django.db.models import Q
from django.core.validators import RegexValidator
from django.conf import settings
from django.core.validators import URLValidator, MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from django.contrib.auth.models import Group
import csv
import io
from .consts import PREFECTURES
from .utils import str_shorten

class AIModel(models.Model):
    MODEL_TYPE_LLM = 'LLM'
    MODEL_TYPE_EMBEDDING = 'EMBEDDING'
    MODEL_TYPE_IMAGE = 'IMAGE'
    MODEL_TYPE_CHOICES = (
        (MODEL_TYPE_LLM, 'LLM'),
        (MODEL_TYPE_EMBEDDING, 'Embedding'),
        (MODEL_TYPE_IMAGE, 'Image'),
    )
    MODEL_CLASS_OPENAI = 'OPENAI'
    MODEL_CLASS_OPENAI_REASONING = 'OPENAI_REASONING'
    MODEL_CLASS_AZURE_OPENAI = 'AZURE_OPENAI'
    MODEL_CLASS_GOOGLE = 'GOOGLE'
    MODEL_CLASS_ANTHROPIC = 'ANTHROPIC'
    MODEL_CLASS_GROQ = 'GROQ'
    MODEL_CLASS_COHERE = 'COHERE'
    MODEL_CLASS_LLAMA_CPP = 'LLAMA_CPP'
    MODEL_CLASS_CHOICES = (
        (MODEL_CLASS_OPENAI, 'OpenAI'),
        (MODEL_CLASS_OPENAI_REASONING, 'OpenAI (Reasoning)'),
        (MODEL_CLASS_AZURE_OPENAI, 'Azure OpenAI'),
        (MODEL_CLASS_GOOGLE, 'Google'),
        (MODEL_CLASS_ANTHROPIC, 'Anthropic'),
        (MODEL_CLASS_GROQ, 'Groq'),
        (MODEL_CLASS_COHERE, 'Cohere'),
        (MODEL_CLASS_LLAMA_CPP, 'Llama.cpp')
    )
    name = models.CharField(max_length=100, verbose_name='名称')
    enabled = models.BooleanField(default=True, verbose_name='有効')
    sort_order = models.IntegerField(default=0, verbose_name='表示順')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    ai_model_type = models.CharField(max_length=20, choices=MODEL_TYPE_CHOICES, default=MODEL_TYPE_LLM, verbose_name='モデルタイプ')
    ai_model_class = models.CharField(max_length=20, choices=MODEL_CLASS_CHOICES, default=MODEL_CLASS_OPENAI, verbose_name='モデルクラス')
    ai_model_name = models.CharField(max_length=100, verbose_name='モデル名')
    options = models.TextField(blank=True, verbose_name='オプション')
    consumption_credits = models.FloatField(default=0, null=False, verbose_name='消費クレジット')
    consumption_credits_ft = models.FloatField(default=None, null=True, blank=True, verbose_name='消費クレジット (FT)')
    input_token_price = models.FloatField(default=0, null=True, blank=True, verbose_name='入力トークン価格')
    output_token_price = models.FloatField(default=0, null=True, blank=True, verbose_name='出力トークン価格')
    dimensions = models.IntegerField(default=0, verbose_name='次元数')
    support_image = models.BooleanField(default=False, verbose_name='画像サポート')
    support_pdf = models.BooleanField(default=False, verbose_name='PDFサポート')
    memo = models.TextField(blank=True, verbose_name='メモ')
    model_card_url = models.URLField(null=True, blank=True, verbose_name='モデルカードURL', help_text='モデルの詳細情報を提供するURL')

    @classmethod
    def get_dict(cls):
        return { id: name for id, name in cls.objects.values_list('id', 'name')}

    def file_accept(self):
        accept = ['text/csv', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'application/vnd.ms-excel']
        if self.support_image:
            accept.append('image/jpeg')
            accept.append('image/png')
        if self.support_pdf:
            accept.append('application/pdf')
        if not self.support_pdf and self.support_image:
            accept.append('application/pdf')
        return ','.join(accept)
    
    def price_ratio(self):
        if self.input_token_price is not None and self.output_token_price is not None:
            return (self.input_token_price + self.output_token_price) / (2.5 + 10.0) * 5.0
        return None
    
    def __str__(self):
        return self.name

    class Meta:
        db_table = 'ai_models'
        indexes = [
            models.Index(fields=['ai_model_type']),
        ]
        verbose_name = 'AIモデル'
        verbose_name_plural = 'AIモデル'


class SearchEngine(models.Model):
    name = models.CharField(max_length=100, verbose_name='名称')
    enabled = models.BooleanField(default=True, verbose_name='有効')
    sort_order = models.IntegerField(default=0, verbose_name='表示順')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    options = models.TextField(blank=True, verbose_name='オプション')
    consumption_credits = models.FloatField(default=0, null=False, verbose_name='消費クレジット')

    @classmethod
    def get_dict(cls):
        return { id: name for id, name in cls.objects.values_list('id', 'name')}

    def __str__(self):
        return self.name

    class Meta:
        db_table = 'search_engines'
        verbose_name = '検索エンジン'
        verbose_name_plural = '検索エンジン'


class KnowledgeStoreManager(models.Manager):
    def get_queryset(self):
        return super(KnowledgeStoreManager, self).get_queryset().filter(deleted=False)


class KnowledgeStore(models.Model):
    TEXT_SEARCH_CONFIG_ENGLISH = 'english'
    TEXT_SEARCH_CONFIG_JAPANESE = 'japanese'
    TEXT_SEARCH_CONFIG_CHOICES = (
        (TEXT_SEARCH_CONFIG_ENGLISH, 'english'),
        (TEXT_SEARCH_CONFIG_JAPANESE, 'japanese'),
    )
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    name = models.CharField(max_length=255, verbose_name='ナレッジストア名')
    identifier = models.UUIDField(unique=True, verbose_name='ナレッジストア識別子')
    status = models.CharField(max_length=20, default='UNKNOWN', verbose_name='ステータス')
    api_key = models.CharField(max_length=64, null=False, blank=True, default='', verbose_name='APIキー')
    description = models.TextField(blank=True, verbose_name='ナレッジストアの説明', help_text='ツールとして使用する場合は、AIが内容を理解できる説明を記述')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    indexer_mode = models.CharField(null=True, verbose_name='インデキサーモード')
    embedding_model = models.ForeignKey(AIModel, null=True, on_delete=models.DO_NOTHING)
    text_search_config = models.CharField(max_length=20, choices=TEXT_SEARCH_CONFIG_CHOICES, default=TEXT_SEARCH_CONFIG_JAPANESE, verbose_name='全文検索時の言語')
    alpha = models.FloatField(default=0.5, verbose_name='ハイブリッド検索時の重み', validators=[MinValueValidator(0.0), MaxValueValidator(1.0)], help_text='1.0に近づけるとベクトル重視、0.0に近づけるとキーワード重視で検索')
    sparse_top_k = models.IntegerField(default=50, null=False, verbose_name='テキスト検索の取得件数', help_text='ハイブリッド検索時のナレッジストアからのテキスト検索の取得件数')
    similarity_cutoff = models.FloatField(default=0.35, verbose_name='類似度の閾値', validators=[MinValueValidator(0.0), MaxValueValidator(1.0)], help_text='0.0〜1.0の範囲で、ナレッジストアから取得する際の類似度の閾値')
    metadata_filter_mode = models.CharField(max_length=20, null=True, verbose_name='メタデータフィルターモード')
    image_recognize_prompt = models.ForeignKey('Prompt', null=True, blank=True, on_delete=models.DO_NOTHING)
    deleted = models.BooleanField(default=False, verbose_name='削除フラグ')

    objects = KnowledgeStoreManager()

    def __str__(self):
        return self.name
    
    @classmethod
    def get_dict(cls, groups):
        return { str(identifier): name for identifier, name in cls.objects.filter(group__in=groups).values_list('identifier', 'name')}

    def document_count(self):
        return KnowledgeDocument.objects.filter(knowledge_store=self).count()

    class Meta:
        db_table = 'knowledge_stores'
        indexes = [
            models.Index(fields=['group']),
        ]
        verbose_name = 'ナレッジストア'
        verbose_name_plural = 'ナレッジストア'


class KnowledgeDocumentManager(models.Manager):
    def get_queryset(self):
        return super(KnowledgeDocumentManager, self).get_queryset().filter(deleted=False)


class KnowledgeDocument(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    knowledge_store = models.ForeignKey(KnowledgeStore, on_delete=models.CASCADE)
    identifier = models.UUIDField(null=False, verbose_name='ドキュメント識別子')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    status = models.CharField(max_length=20, default='UNKNOWN', verbose_name='ステータス')
    source_type = models.CharField(max_length=10, verbose_name='文書タイプ')
    source = models.CharField(max_length=255, blank=True, verbose_name='文書ソース')
    text_source = models.TextField(blank=True, verbose_name='テキスト')
    indexer_options = models.JSONField(null=True, verbose_name='インデキサーオプション')
    last_run_start_at = models.DateTimeField(null=True, blank=True, verbose_name='最終実行開始日時')
    last_run_end_at = models.DateTimeField(null=True, blank=True, verbose_name='最終実行終了日時')
    indexer_last_error = models.TextField(null=True, blank=True, verbose_name='インデキサー最終エラー')
    job_id = models.UUIDField(null=True, verbose_name='ジョブID')
    deleted = models.BooleanField(default=False, verbose_name='削除フラグ')

    objects = KnowledgeDocumentManager()

    def clean(self):
        if self.source_type == 'URL':
            validator = URLValidator()
            try:
                validator(self.source)
            except ValidationError:
                raise ValidationError({'source': '無効なURLです。'})

    def get_title(self):
        title = None
        if self.source_type == 'TEXT':
            if len(self.text_source) > 30:
                title = self.text_source[0:30] + '...'
            else:
                title = self.text_source
        elif self.source_type in ('URL', 'FILE', 'IMAGE_DOC', 'CSV'):
            if self.text_source is not None and self.text_source != '':
                first_line = self.text_source.split('\n')[0]
                if len(first_line) > 30:
                    title = first_line[0:30] + '...'
                else:
                    title = first_line
            else:
                if len(self.source) > 50:
                    title = self.source[0:50] + '...'
                else:
                    title = self.source
        elif self.source_type == 'SITEMAP':
            title = self.source
            if self.text_source is not None and self.text_source != '':
                csv_data = io.StringIO(self.text_source)
                reader = csv.reader(csv_data)
                results = list(reader)
                for result in results:
                    if result[0] == 'SUCCESS':
                        title = result[2]
                        break
        if title is not None and title == '':
            if self.text_source != '':
                title = self.text_source[0:30]
            else:
                title = self.source[0:30]
        return title

    class Meta:
        db_table = 'knowledge_documents'
        indexes = [
            models.Index(fields=['knowledge_store']),
            models.Index(fields=['identifier']),
            models.Index(fields=['job_id']),
            models.Index(fields=['knowledge_store', 'identifier']),
            models.Index(fields=['knowledge_store', 'job_id']),
        ]
        verbose_name = '文書'
        verbose_name_plural = '文書'


class Prompt(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    name = models.CharField(max_length=255, verbose_name='プロンプト名')
    identifier = models.UUIDField(unique=True, verbose_name='プロンプト識別子')
    api_key = models.CharField(max_length=64, null=False, blank=True, default='', verbose_name='APIキー')
    description = models.TextField(blank=True, verbose_name='メモ')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    system_message = models.TextField(verbose_name='システムメッセージ', help_text='AIの動作指示を記述します。')
    use_model = models.ForeignKey(AIModel, null=True, on_delete=models.DO_NOTHING, related_name='prompts_using_model', verbose_name='使用モデル')
    custom_model_name = models.CharField(max_length=255, default='', blank=True, verbose_name='カスタムモデル名', help_text='ファインチューニングしたモデルのID（カスタムAPIキーを使用してください）')
    temperature = models.FloatField(default=0.7, verbose_name='出力のランダムさ', validators=[MinValueValidator(0.0), MaxValueValidator(2.0)], help_text='GPT-5及び推論モデルでは使用できません。')
    max_tokens = models.IntegerField(null=True, blank=True, verbose_name='最大トークン')
    knowledge_store = models.ForeignKey(KnowledgeStore, null=True, blank=True, on_delete=models.DO_NOTHING, verbose_name='ナレッジストア')
    use_hybrid_search = models.BooleanField(default=True, verbose_name='ハイブリッドサーチを使用する')
    top_k = models.IntegerField(default=10, null=False, verbose_name='取得件数', help_text='ナレッジストアからの取得件数')
    reranker_top_n = models.IntegerField(default=5, null=False, verbose_name='リランク後の取得件数', help_text='取得したナレッジのリランク後の取得件数（0の場合、リランクを使用しない）')
    session_rag_mode = models.CharField(default='latest', max_length=10, blank=True, verbose_name='チャット時のRAGモード')
    history_window = models.IntegerField(default=3, null=False, verbose_name='会話履歴のウィンドウサイズ', help_text='会話履歴の参照数を指定します。チャット時のRAGモードがWindowの場合のみ有効です。')
    condense_query = models.BooleanField(default=False, verbose_name='会話履歴を要約する', help_text='ナレッジストアを使用する場合に、会話履歴を要約します。')
    search_engine = models.ForeignKey(SearchEngine, null=True, blank=True, on_delete=models.DO_NOTHING, verbose_name='検索エンジン')
    allow_origins = models.TextField(blank=True, verbose_name='許可オリジン')
    use_chat = models.BooleanField(default=False, verbose_name='ナレッジチャットで使用する')
    use_ai_app = models.CharField(max_length=10, null=True, blank=True, default='', verbose_name='AIアプリとして使用する', help_text='標準モードではAIが自動的に選択肢の提案などを行います。')
    use_chat_analytics = models.BooleanField(default=False, verbose_name='チャット分析を有効にする')
    initial_message = models.TextField(blank=True, verbose_name='AIアプリのユーザー初期メッセージ')
    use_examples = models.BooleanField(default=False, verbose_name='サンプル文例を使用して文章を生成する')
    json_output = models.BooleanField(default=False, verbose_name='JSONで出力する')
    json_list_output = models.BooleanField(default=False, verbose_name='JSON出力時にリストにする')
    use_rag_tool = models.BooleanField(default=False, verbose_name='ナレッジストアをツールとして使用する')
    force_rag_tool_use = models.BooleanField(default=False, verbose_name='ナレッジストアを必ず使用する', help_text='AIがナレッジストアを使用するように強制します。')
    use_data_agent = models.BooleanField(default=False, verbose_name='データ分析を行う')
    use_auto_suggest = models.BooleanField(default=False, verbose_name='AIで関連質問を提案する')
    auto_suggest_prompt = models.TextField(blank=True, verbose_name='関連質問提案プロンプト', help_text='関連質問を提案する際のプロンプトを記述します。')
    use_image_model = models.ForeignKey(AIModel, null=True, on_delete=models.DO_NOTHING, related_name='prompts_using_image_model', verbose_name='使用モデル（画像生成）')
    is_template = models.BooleanField(default=False, verbose_name='テンプレートとして使用する')
    app_icon = models.CharField(max_length=50, default='', blank=True, verbose_name='アイコン', help_text='Feather Iconsの名前を指定します。')
    app_icon_color = models.CharField(max_length=7, default='#4b5563', blank=True, verbose_name='アイコンカラー', validators=[RegexValidator(regex=r'^#[0-9a-fA-F]{6}$', message='カラーコード（#RRGGBB）を入力してください。')])
    app_bg_color = models.CharField(max_length=7, default='#f8fafc', blank=True, verbose_name='背景カラー', validators=[RegexValidator(regex=r'^#[0-9a-fA-F]{6}$', message='カラーコード（#RRGGBB）を入力してください。')])

    def api_url(self):
        from django.conf import settings
        return f'{settings.API_ROOT}/{self.identifier}/generate'

    def __str__(self):
        return self.name

    @classmethod
    def get_dict(cls, groups):
        return { str(identifier): name for identifier, name in cls.objects.filter(group__in=groups).values_list('identifier', 'name')}

    class Meta:
        db_table = 'prompts'
        indexes = [
            models.Index(fields=['group']),
            models.Index(fields=['is_template']),
        ]
        verbose_name = 'プロンプト'
        verbose_name_plural = 'プロンプト'


class PromptExample(models.Model):
    prompt = models.ForeignKey(Prompt, on_delete=models.CASCADE)
    identifier = models.UUIDField(unique=True, verbose_name='プロンプトサンプル識別子')
    question = models.TextField(blank=False, null=False, verbose_name='サンプル質問')
    answer = models.TextField(blank=False, null=False, verbose_name='サンプル回答')
    enabled = models.BooleanField(default=True, verbose_name='有効')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')

    def question_popup_title(self):
        return str_shorten(self.question, 20)

    def question_popup_content(self):
        return str_shorten(self.question, 300)

    def answer_popup_title(self):
        return str_shorten(self.answer, 20)

    def answer_popup_content(self):
        return str_shorten(self.answer, 300)

    class Meta:
        db_table = 'prompt_examples'
        indexes = [
            models.Index(fields=['prompt'])
        ]
        verbose_name = 'プロンプトサンプル'
        verbose_name_plural = 'プロンプトサンプル'


class OutputParam(models.Model):
    prompt = models.ForeignKey(Prompt, on_delete=models.CASCADE)
    param_key = models.CharField(max_length=50, blank=False, null=False, verbose_name='キー')
    param_value = models.CharField(max_length=255, blank=True, null=True, verbose_name='値')
    required = models.BooleanField(default=False, verbose_name='必須')
    description = models.CharField(max_length=512, blank=True, null=True, verbose_name='パラメータの説明')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')

    class Meta:
        db_table = 'output_params'
        indexes = [
            models.Index(fields=['prompt'])
        ]
        verbose_name = '出力パラメータ'
        verbose_name_plural = '出力パラメータ'


class Tool(models.Model):
    prompt = models.ForeignKey(Prompt, on_delete=models.CASCADE)
    name = models.CharField(max_length=20, verbose_name='ツール名（英数字）', validators=[
        RegexValidator(regex='^[a-zA-Z0-9_]*$', message='英数字とアンダーバーのみを含めることができます。', code='invalid_name')
    ])
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    description = models.TextField(blank=False, null=False, verbose_name='ツールの説明')
    tool_type = models.CharField(max_length=20, verbose_name='ツールタイプ')
    enabled = models.BooleanField(default=True, verbose_name='有効')
    api_url = models.URLField(null=True, blank=True, verbose_name='URL')
    api_method = models.CharField(max_length=20, null=True, blank=True, verbose_name='メソッド')
    invoke_prompt = models.ForeignKey(Prompt, related_name='invoke_prompt', on_delete=models.DO_NOTHING, null=True, blank=True, verbose_name='実行するプロンプト')
    exec_code = models.TextField(null=True, blank=True, verbose_name='実行するコード')
    force_tool_use = models.BooleanField(default=False, verbose_name='このツールを必ず使用する', help_text='AIがツールを使用するように強制します。')

    class Meta:
        db_table = 'tools'
        indexes = [
            models.Index(fields=['prompt'])
        ]
        verbose_name = 'ツール'
        verbose_name_plural = 'ツール'


class ToolParam(models.Model):
    tool = models.ForeignKey(Tool, on_delete=models.CASCADE)
    param_key = models.CharField(max_length=20, blank=False, null=False, verbose_name='キー')
    param_value = models.CharField(max_length=255, blank=True, null=True, verbose_name='値')
    description = models.CharField(max_length=255, blank=True, null=True, verbose_name='パラメータの説明')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')

    class Meta:
        db_table = 'tool_params'
        indexes = [
            models.Index(fields=['tool'])
        ]
        verbose_name = 'ツールパラメータ'
        verbose_name_plural = 'ツールパラメータ'
    

class Profile(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    last_name = models.CharField(max_length=100, blank=True, verbose_name='姓')
    first_name = models.CharField(max_length=100, blank=True, verbose_name='名')

    class Meta:
        db_table = 'profiles'
        verbose_name = 'アカウント設定'
        verbose_name_plural = 'アカウント設定'


class Reseller(models.Model):
    name = models.CharField(max_length=255, verbose_name='リセラー名')
    code = models.CharField(max_length=50, unique=True, null=True, blank=True, verbose_name='リセラーコード')
    postal_code = models.CharField(max_length=8, blank=True, verbose_name='郵便番号')
    prefecture = models.CharField(max_length=10, blank=True, verbose_name='都道府県')
    address_1 = models.CharField(max_length=100, blank=True, verbose_name='住所1')
    address_2 = models.CharField(max_length=100, blank=True, verbose_name='住所2')
    phone = models.CharField(max_length=20, blank=True, verbose_name='電話番号')
    email = models.EmailField(null=True, blank=True, verbose_name='メールアドレス')

    class Meta:
        db_table = 'resellers'
        verbose_name = 'リセラー'
        verbose_name_plural = 'リセラー'


class GroupProfile(models.Model):
    CHARGE_PLAN_NO_CHARGE_PLAN = 'NO_CHARGE_PLAN'
    CHARGE_PLAN_PAID = 'PAID'
    CHARGE_PLAN_PAID_BUSINESS = 'PAID_BUSINESS'
    CHARGE_PLAN_CUSTOM = 'CUSTOM'
    CHARGE_PLAN_OWNER = 'OWNER'
    CHARGE_PLAN_CHOICES = (
        (CHARGE_PLAN_NO_CHARGE_PLAN, '請求プランなし'),
        (CHARGE_PLAN_PAID, '支払済み'),
        (CHARGE_PLAN_PAID_BUSINESS, '支払済み (Biz)'),
        (CHARGE_PLAN_CUSTOM, 'カスタム'),
        (CHARGE_PLAN_OWNER, 'オーナー'),
    )
    group = models.OneToOneField(Group, on_delete=models.CASCADE)
    name = models.CharField(max_length=255, blank=True, verbose_name='グループ名')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    company_name = models.CharField(max_length=100, blank=True, verbose_name='会社名')
    postal_code = models.CharField(max_length=8, blank=True, verbose_name='郵便番号')
    prefecture = models.CharField(max_length=10, blank=True, verbose_name='都道府県')
    address_1 = models.CharField(max_length=100, blank=True, verbose_name='住所1')
    address_2 = models.CharField(max_length=100, blank=True, verbose_name='住所2')
    phone = models.CharField(max_length=20, blank=True, verbose_name='電話番号')
    charge_plan = models.CharField(max_length=20, choices=CHARGE_PLAN_CHOICES, default='NO_CHARGE_PLAN', verbose_name='請求プラン')    
    owner_user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.DO_NOTHING)
    reseller = models.ForeignKey(Reseller, null=True, blank=True, on_delete=models.DO_NOTHING)
    monthly_consumption_credits = models.IntegerField(default=0, verbose_name='月間消費クレジット')
    monthly_consumption_updated_at = models.DateTimeField(null=True, blank=True, verbose_name='月間消費更新日時')

    @property
    def effective_charge_plan(self):
        """機能の制限に使う請求プラン。

        請求プランによる制限はSaaS機能（SAAS_FEATURES_ENABLED=1）のときだけかける。
        無効のときは、どのグループも制限のないOWNERとして扱う。
        """
        if not settings.SAAS_FEATURES_ENABLED:
            return GroupProfile.CHARGE_PLAN_OWNER
        return self.charge_plan

    def is_paid_user(self):
        return self.charge_plan in [GroupProfile.CHARGE_PLAN_PAID, GroupProfile.CHARGE_PLAN_PAID_BUSINESS, GroupProfile.CHARGE_PLAN_CUSTOM]

    @property
    def prefecture_name(self):
        for code, name in PREFECTURES:
            if code == self.prefecture:
                return name
        return ''

    class Meta:
        db_table = 'group_profiles'
        verbose_name = 'グループ設定'
        verbose_name_plural = 'グループ設定'


class Config(models.Model):
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    config_key = models.CharField(max_length=100, verbose_name='設定キー')
    config_value = models.CharField(max_length=255, blank=True, verbose_name='設定値')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')

    class Meta:
        db_table = 'configs'
        indexes = [
            models.Index(fields=['group']),
        ]
        verbose_name = '動作設定'
        verbose_name_plural = '動作設定'


class UserConfig(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    config_key = models.CharField(max_length=100, verbose_name='設定キー')
    config_value = models.CharField(max_length=255, blank=True, verbose_name='設定値')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')

    class Meta:
        db_table = 'user_configs'
        indexes = [
            models.Index(fields=['user']),
        ]
        verbose_name = 'ユーザー設定'
        verbose_name_plural = 'ユーザー設定'


class GroupMemberRole(models.Model):
    ROLE_CREATOR = 'CREATOR'
    ROLE_CHAT_ONLY = 'CHAT_ONLY'
    ROLE_CHOICES = (
        (ROLE_CREATOR, 'プロンプト作成者'),
        (ROLE_CHAT_ONLY, 'チャットユーザー'),
    )
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    modified_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='CREATOR', verbose_name='権限')

    class Meta:
        db_table = 'group_member_roles'
        indexes = [
            models.Index(fields=['group', 'user']),
        ]
        verbose_name = 'グループメンバー権限'
        verbose_name_plural = 'グループメンバー権限'


class ChatAnalyticsDaily(models.Model):
    """
    日次チャット分析集計を保持するモデル。
    generation_logsをバッチで集計し、ダッシュボード表示用に使用する。
    """
    date = models.DateField(verbose_name='集計日')  # JST基準の集計日
    prompt_identifier = models.UUIDField(verbose_name='プロンプト識別子')
    group = models.ForeignKey(Group, on_delete=models.CASCADE, verbose_name='グループ')
    user_key = models.CharField(max_length=255, null=True, blank=True, verbose_name='ユーザーキー')  # NULL時は全体集計
    msg_count = models.IntegerField(default=0, verbose_name='メッセージ数（ユーザー発話）')
    turn_count = models.IntegerField(default=0, verbose_name='ターン数（ユーザー+AI）')
    token_in_sum = models.IntegerField(null=True, blank=True, verbose_name='入力トークン合計')
    token_out_sum = models.IntegerField(null=True, blank=True, verbose_name='出力トークン合計')
    latency_avg_ms = models.IntegerField(null=True, blank=True, verbose_name='平均レイテンシ(ms)')
    keywords = models.JSONField(null=True, blank=True, verbose_name='キーワード頻度')
    topics = models.JSONField(null=True, blank=True, verbose_name='トピック頻度')
    sample_questions = models.JSONField(null=True, blank=True, verbose_name='代表質問サンプル')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')

    class Meta:
        db_table = 'chat_analytics_daily'
        unique_together = ('date', 'prompt_identifier', 'user_key')
        constraints = [
            models.UniqueConstraint(
                fields=['date', 'prompt_identifier'],
                condition=Q(user_key__isnull=True),
                name='chat_analytics_daily_unique_null_user_key',
            ),
        ]
        indexes = [
            models.Index(fields=['date', 'prompt_identifier']),
            models.Index(fields=['prompt_identifier', 'user_key', 'date']),
        ]
        verbose_name = 'チャット分析日次集計'
        verbose_name_plural = 'チャット分析日次集計'


class BatchJob(models.Model):
    """
    ディスパッチャー（core/batch-dispatcher）が参照するジョブ定義。
    コード変更なしでジョブ追加・更新ができるようにデータドリブンで管理する。

    handler_nameで実行するハンドラを選ぶ（core/batch-dispatcher/app/dispatcher.py:
    JOB_HANDLERS）。
    run_requested_atが入っている行は、cronやenabledにかかわらず次のポーリングで
    1回実行される（チャット分析の手動実行など）。
    """
    HANDLER_CHAT_LOG_ANALYTICS = 'chat_log_analytics'
    HANDLER_MESSAGE_HISTORY_CLEANUP = 'message_history_cleanup'
    HANDLER_KNOWLEDGE_REINDEX = 'knowledge_reindex'

    job_name = models.CharField(max_length=100, primary_key=True, verbose_name='ジョブ名')
    handler_name = models.CharField(max_length=255, verbose_name='ハンドラ名')
    cron = models.CharField(max_length=100, verbose_name='Cron式')
    tz = models.CharField(max_length=50, default='Asia/Tokyo', verbose_name='タイムゾーン')
    enabled = models.BooleanField(default=True, verbose_name='有効')
    payload = models.JSONField(null=True, blank=True, verbose_name='ベースペイロード')
    timeout_sec = models.IntegerField(default=900, verbose_name='想定タイムアウト(秒)')
    max_retry = models.IntegerField(default=1, verbose_name='再試行回数')
    concurrency_key = models.CharField(max_length=100, null=True, blank=True, verbose_name='同時起動排他キー')
    last_dispatched_at = models.DateTimeField(null=True, blank=True, verbose_name='最終ディスパッチ時刻')
    run_requested_at = models.DateTimeField(null=True, blank=True, verbose_name='即時実行要求時刻')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')
    updated_at = models.DateTimeField(auto_now=True, verbose_name='更新日時')

    class Meta:
        db_table = 'batch_jobs'
        indexes = [
            models.Index(fields=['enabled']),
            models.Index(fields=['concurrency_key']),
        ]
        verbose_name = 'バッチジョブ定義'
        verbose_name_plural = 'バッチジョブ定義'


class BatchJobRun(models.Model):
    """
    ディスパッチャーによるジョブ起動履歴。
    実行結果や重複スキップを記録し、運用監視に用いる。
    """
    STATUS_INVOKED = 'invoked'
    STATUS_INVOKE_FAILED = 'invoke_failed'
    STATUS_SKIPPED_LOCKED = 'skipped_locked'
    STATUS_CHOICES = (
        (STATUS_INVOKED, '実行済み'),
        (STATUS_INVOKE_FAILED, '実行失敗'),
        (STATUS_SKIPPED_LOCKED, 'ロックによりスキップ'),
    )

    run_id = models.UUIDField(primary_key=True, verbose_name='実行ID')
    job_name = models.ForeignKey(BatchJob, on_delete=models.CASCADE, db_column='job_name', verbose_name='ジョブ名')
    scheduled_for = models.DateTimeField(verbose_name='スケジュール時刻')
    invoked_at = models.DateTimeField(verbose_name='起動時刻')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, verbose_name='ステータス')
    # 現在は使っていない（常にnull）。
    invoke_request_id = models.CharField(max_length=100, null=True, blank=True, verbose_name='リクエストID')
    error_message = models.TextField(null=True, blank=True, verbose_name='エラーメッセージ')
    payload = models.JSONField(null=True, blank=True, verbose_name='渡したペイロード')
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='作成日時')

    class Meta:
        db_table = 'batch_job_runs'
        indexes = [
            models.Index(fields=['job_name', '-invoked_at']),
            models.Index(fields=['status']),
        ]
        verbose_name = 'バッチジョブ実行履歴'
        verbose_name_plural = 'バッチジョブ実行履歴'
