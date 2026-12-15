from pydantic import BaseModel, Field
from typing import Optional, List, Literal, Dict, Any, Union


class RagParamsPrompt(BaseModel):
    use_hybrid_search: Optional[bool] = Field(default=None, description='HYBRID検索の有効/無効。未指定時はプロンプト既定値。')
    top_k: Optional[int] = Field(default=None, description='初段の類似検索件数。未指定時はプロンプト既定値。')
    reranker_top_n: Optional[int] = Field(default=None, description='LLM再ランク後の最終件数。未指定時はプロンプト既定値。')
    condense_query: Optional[bool] = Field(default=None, description='履歴付き検索時にクエリ圧縮を有効化。')
    history_window: Optional[int] = Field(default=None, description='windowモード時の直近ヒューマン発話数。')
    session_rag_mode: Optional[Literal['latest','window','all']] = Field(default=None, description='latest=最新発話のみ, window=直近履歴のみ, all=全履歴。')


class RagParamsKnowledgeStore(BaseModel):
    alpha: Optional[float] = Field(default=None, description='HYBRIDのdense/sparse混合比。0.0〜1.0')
    sparse_top_k: Optional[int] = Field(default=None, description='HYBRID時のBM25候補件数。')
    similarity_cutoff: Optional[float] = Field(default=None, description='類似度の下限。0〜1。')
    metadata_filter_mode: Optional[Literal['none','basic','all']] = Field(default=None, description='none=フィルタなし, basic=ナレッジ名とCSVのID項目, all=ナレッジ名とCSVの全項目。')


class RagParams(BaseModel):
    prompt: Optional[RagParamsPrompt] = Field(default=None, description='プロンプト（ユースケース）由来のRAG設定')
    knowledge_store: Optional[RagParamsKnowledgeStore] = Field(default=None, description='コーパス（ナレッジストア）由来のRAG設定')


class GenerateQuery(BaseModel):
    prompt: str = Field(description='ユーザーによるプロンプトをセットします。`{str1}`のようにしてパラメータを追加することができます。')
    params: Optional[dict] = Field(default=None, description='promptでパラメータを使用した場合、その値を`{"str1": "value1"}`のようなobjectをセットします。')
    system_params: Optional[dict] = Field(default=None, description='システムメッセージのパラメータをセットします。')
    rag_params: Optional[RagParams] = Field(default=None, description='RAGの検索・再ランク設定（prompt/knowledge_storeの名前空間で指定）。')
    streaming: bool = Field(default=False, description='ストリーミングレスポンスが必要な場合は`true`をセットします。')
    temperature: Optional[float] = Field(default=None, description='temperatureをセットします。セットしない場合はコンソールのプロンプト画面で設定された値が使用されます。')
    max_tokens: Optional[int] = Field(default=None, description='max_tokensをセットします。セットしない場合はコンソールのプロンプト画面で設定された値が使用されます。')
    base64_image: Optional[str|List[str]] = Field(default=None, description='画像ファイルをBase64エンコードした文字列をURL形式（data:<MIMEタイプ>;base64,<Base64エンコードした文字列>）でセットします。画像入力に対応したモデルを使用した場合のみ有効です。')
    base64_pdf: Optional[str|List[str]] = Field(default=None, description='PDFファイルをBase64エンコードした文字列をURL形式（data:<MIMEタイプ>;base64,<Base64エンコードした文字列>）でセットします。PDF入力に対応したモデルを使用した場合のみ有効です。')
    pdf_image_scale: Optional[float] = Field(default=None, description='PDFを画像化する際のレンダリング倍率（1.0=等倍）。未指定時は2.0。')
    base64_data: Optional[str|List[str]] = Field(default=None, description='ExcelファイルをBase64エンコードした文字列をURL形式（data:<MIMEタイプ>;base64,<Base64エンコードした文字列>）でセットします。')
    csv_data: Optional[str|List[str]] = Field(default=None, description='データ分析を行いたい場合にCSVデータを文字列としてセットします。')
    lookup_key: Optional[str] = Field(default=None, description='後で生成結果を取得したい場合に使用する検索キーをセットします。プロンプトの単位でユニークな検索キーをセットするようにしてください。')
    session: Optional[bool] = Field(default=False, description='セッション管理をする場合は`true`をセットします。チャットボットとして活用する際に使用する設定です。')
    session_id: Optional[str] = Field(default=None, description='セッション管理を使用する場合にセッションIDをセットします。設定しない場合は自動的に発番されます。')
    # session_rag_mode は rag_params.prompt.session_rag_mode に移行（トップレベルは廃止）
    message_histories: Optional[list] = Field(default=None, description='セッションの会話履歴をフロントエンドでセットします。セットしない場合はサービスで管理された会話履歴を使用します。')
    user_key: Optional[str] = Field(default=None, description='ユーザー管理を使用する場合にユーザーを識別する値をセットします。')
    response_context: Optional[bool] = Field(default=False, description='レスポンスにRAGで使用した情報をセットする場合は`true`をセットします。')
    ai_app: Optional[bool] = Field(default=False, description='AIアプリケーションとして使用する場合は`true`をセットします。')
    auto_suggest: Optional[bool] = Field(default=False, description='`true`を指定すると、会話の続きを行うための次の質問候補をレスポンスに含めます。')
    debug: Optional[bool] = Field(default=False, description='デバッグモードを有効にする場合は`true`をセットします。')
    reasoning_effort: Optional[str] = Field(default=None, description="推論モデル使用時のeffortを指定します。'low'|'medium'|'high' を想定。未指定時は既定値を使用します。")
    tool_recursion_limit: Optional[int] = Field(default=None, description='LangGraphエージェントの最大ステップ数（再帰上限）。未指定時はサーバ設定値を使用します。')
    # 'generate'以外を指定した場合はバリデーションエラー（422）になる。
    job_kind: Literal['generate'] = Field(default='generate', description='ジョブ種別。現在は生成ジョブ（generate）のみ。')

    def image_base64_string(self, index: Optional[int] = None) -> Optional[str]:
        if self.base64_image:
            if isinstance(self.base64_image, list) and index is not None:
                for i, image in enumerate(self.base64_image):
                    if image.startswith('data:') and i == index:
                        return image.split(',')[1]
            elif isinstance(self.base64_image, str):
                if self.base64_image.startswith('data:'):
                    return self.base64_image.split(',')[1]
        return None
    
    def image_base64_mime_type(self, index: Optional[int] = None) -> Optional[str]:
        if self.base64_image:
            if isinstance(self.base64_image, list) and index is not None:
                for i, image in enumerate(self.base64_image):
                    if image.startswith('data:') and i == index:
                        return image.split(';')[0].split(':')[1]
            elif isinstance(self.base64_image, str):
                if self.base64_image.startswith('data:'):
                    return self.base64_image.split(';')[0].split(':')[1]
        return None

    def pdf_base64_string(self, index: Optional[int] = None) -> Optional[str]:
        if self.base64_pdf:
            if isinstance(self.base64_pdf, list) and index is not None:
                for i, pdf in enumerate(self.base64_pdf):
                    if pdf.startswith('data:') and i == index:
                        return pdf.split(',')[1]
            elif isinstance(self.base64_pdf, str):
                if self.base64_pdf.startswith('data:'):
                    return self.base64_pdf.split(',')[1]
        return None


class GenerateResponse(BaseModel):
    prompt_name: str = Field(description='使用したプロンプトの名称')
    generated_at: str = Field(description='生成を開始した日時（ISO8601形式）')
    system_message: str = Field(description='生成に使用されたシステムプロンプト')
    human_message: str = Field(description='生成に使用されたユーザープロンプト')
    ai_message: str = Field(description='生成された文章')
    output_data: Optional[dict] = Field(default=None, description='出力制御でJSON出力を指定した場合の生成結果（streaming:trueの場合はfinal_response:trueでのみ出力）')
    extra_payload: Optional[Dict[str, Any]] = Field(default=None, description='ai_app/auto_suggest用の追加メタ（type, options など）')
    generation_time: float = Field(description='生成にかかった時間（秒）')
    session_id: Optional[str] = Field(default=None, description='セッションを使用する場合、セッションID')
    final_response: Optional[bool] = Field(default=None, description='ストリーミングレスポンスの場合、最後のレスポンスではtrue')
    context: Optional[list] = Field(default=None, description='RAGで使用した情報')
    flow_responses: Optional[list] = Field(default=None, description='フローレスポンスのリスト')


class GenerateImageQuery(BaseModel):
    prompt: str = Field(description='画像生成のテキストプロンプト')
    size: Optional[str] = Field(default=None, description='画像サイズ（WxH形式, 例: 1024x1024）。指定時は aspect_ratio より優先。')
    aspect_ratio: Optional[str] = Field(default=None, description='アスペクト比（例: 1:1, 16:9, 9:16）')
    session: Optional[bool] = Field(default=False, description='セッション管理をする場合は`true`をセットします。')
    session_id: Optional[str] = Field(default=None, description='セッション管理を使用する場合にセッションIDをセットします。')
    user_key: Optional[str] = Field(default=None, description='ユーザー管理を使用する場合にユーザーを識別する値をセットします。')
    system_params: Optional[dict] = Field(default=None, description='システムメッセージのパラメータをセットします。')
    debug: Optional[bool] = Field(default=False, description='デバッグモードを有効にする場合は`true`をセットします。')


class GenerateImageResponse(BaseModel):
    ai_message: str = Field(description='生成結果の Markdown 形式メッセージ（![](url) を含む）')
    image_url: str = Field(description='画像のURL（このAPIの`/{identifier}/images/{filename}`）')
    image_key: Optional[str] = Field(default=None, description='画像の保存先のキー（`{identifier}/{filename}`）')
    generated_at: Optional[str] = Field(default=None, description='生成を開始した日時（ISO8601形式）')


class LookupQuery(BaseModel):
    lookup_key: str = Field(description='生成時に指定した検索キーを指定します。')


class LookupResponse(BaseModel):
    prompt_identifier: str = Field(description='使用したプロンプトの識別子')
    input_tokens: Optional[int] = Field(description='入力トークン数')
    output_tokens: Optional[int] = Field(description='出力トークン数')
    system_message: Optional[str] = Field(description='生成に使用されたシステムプロンプト')
    human_message: Optional[str] = Field(description='生成に使用したユーザープロンプト')
    ai_message: str = Field(description='生成された文章')
    start_time: Optional[str] = Field(description='生成を開始した日時（ISO8601形式）')
    generation_time: Optional[float] = Field(description='生成にかかった時間（秒）')
    knowledge_store_identifier: Optional[str] = Field(description='使用したナレッジストアの識別子')
    lookup_key: str = Field(description='検索キー')
    flow_responses: Optional[list] = Field(default=None, description='フローレスポンス（forward元の結果など）')


class SessionsQuery(BaseModel):
    end_date: Optional[str] = Field(default=None, description='取得する最終日時（例`2024-04-01`）nullを指定した場合は現在日時')
    days: Optional[int] = Field(default=7, description='`end_date`から遡って取得する日数')
    user_key: Optional[str] = Field(default=None, description='ユーザーを限定して取得する場合、生成時に指定した`user_key`を指定')


class SessionMessage(BaseModel):
    role: str = Field(description='発話したロール `user`または`ai`')
    message: List[str] = Field(description='発話内容')
    context: Optional[list] = Field(default=None, description='RAGで使用した情報（`role`が`ai`の場合のみ）')


class SessionResponse(BaseModel):
    session_id: str = Field(description='セッションID')
    messages: List[SessionMessage] = Field(description='セッション内のメッセージ')
    generated_at: str = Field(description='生成を開始した日時（ISO8601形式）')

class SessionsResponse(BaseModel):
    sessions: List[SessionResponse] = Field(description='取得できたセッション')


class GenerationLogContextResponse(BaseModel):
    score: Optional[Union[str, int, float]] = Field(default=None, description='検索結果のスコア')
    knowledge_document_identifier: Optional[str] = Field(default=None, description='ナレッジドキュメント識別子')
    file_name: Optional[str] = Field(default=None, description='参照元ファイル名')
    display_file_name: Optional[str] = Field(default=None, description='表示用ファイル名')
    image_recognize_log: Optional[str] = Field(default=None, description='画像認識ログ識別子')
    page_content: Optional[str] = Field(default=None, description='参照したページまたはドキュメントの内容')
    type: Optional[str] = Field(default=None, description='コンテキスト種別')
    page_label: Optional[Union[str, int]] = Field(default=None, description='参照ページ番号またはラベル')
    knowledge_store_identifier: Optional[str] = Field(default=None, description='ナレッジストア識別子')
    title: Optional[str] = Field(default=None, description='参照元タイトル')
    priority: Optional[Union[str, int]] = Field(default=None, description='参照元の優先度')
    url: Optional[str] = Field(default=None, description='参照元URL')

    class Config:
        extra = 'allow'


class GenerationLogResponse(BaseModel):
    ai_message: Optional[str] = Field(default=None, description='生成された文章')
    context: Optional[List[GenerationLogContextResponse]] = Field(default=None, description='RAGで使用した情報')
    generated_at: str = Field(description='生成を開始した日時（ISO8601形式）')
    generation_time: Optional[Union[str, int, float]] = Field(default=None, description='生成にかかった時間（秒）')
    group_id: Optional[Union[str, int]] = Field(default=None, description='グループID')
    human_message: Optional[str] = Field(default=None, description='生成に使用したユーザープロンプト')
    input_image_size: Optional[Union[str, int]] = Field(default=None, description='入力画像サイズ')
    input_tokens: Optional[Union[str, int]] = Field(default=None, description='入力トークン数')
    knowledge_store_identifier: Optional[str] = Field(default=None, description='使用したナレッジストアの識別子')
    max_tokens: Optional[Union[str, int]] = Field(default=None, description='最大出力トークン数')
    model_api_key_mode: Optional[str] = Field(default=None, description='モデルAPIキーの利用モード')
    output_tokens: Optional[Union[str, int]] = Field(default=None, description='出力トークン数')
    prompt_identifier: str = Field(description='使用したプロンプトの識別子')
    save_content: Optional[bool] = Field(default=None, description='ログに生成内容を保存したか')
    search_engine_id: Optional[Union[str, int]] = Field(default=None, description='検索エンジンID')
    session_id: Optional[str] = Field(default=None, description='セッションID')
    status: Optional[str] = Field(default=None, description='生成ステータス')
    system_message: Optional[str] = Field(default=None, description='生成に使用されたシステムプロンプト')
    temperature: Optional[Union[str, int, float]] = Field(default=None, description='生成時のtemperature')
    total_generation_time: Optional[Union[str, int, float]] = Field(default=None, description='総生成時間（秒）')
    use_model_id: Optional[Union[str, int]] = Field(default=None, description='使用モデルID')

    class Config:
        extra = 'allow'


class GenerationLogsResponse(BaseModel):
    logs: List[GenerationLogResponse] = Field(description='生成ログ一覧')

class ErrorResponse(BaseModel):
    detail: str


class JobStage(BaseModel):
    code: str
    label: str
    ordinal: int
    total_stages: int


class JobError(BaseModel):
    user_message: str
    developer_message: Optional[str] = None
    code: Optional[str] = None


class JobEvent(BaseModel):
    timestamp: str
    stage: Optional[str] = None
    message: str
    payload: Optional[dict[str, Any]] = None


class JobEnqueueResponse(BaseModel):
    job_id: str = Field(description='ジョブID（= lookup_key）')
    status: Literal['queued'] = Field(description='受け付け時は常にqueued')
    status_url: Optional[str] = Field(default=None, description='ジョブ状態を取得するURL')
    result_lookup_key: str = Field(description='結果取得用のlookup_key（通常はjob_idと同一）')
    poll_after_seconds: int = Field(default=2, description='クライアントが再ポーリングする推奨秒数')
    submitted_at: str = Field(description='ジョブを受け付けた日時（ISO8601）')


class JobStatusResponse(BaseModel):
    job_id: str = Field(description='ジョブID（= lookup_key）')
    status: Literal['queued','planning','researching','synthesizing','finalizing','completed','failed','cancelled'] = Field(description='ジョブの現在ステータス')
    result_available: bool = Field(description='/lookupで結果が取得可能か')
    generated_at: Optional[str] = Field(default=None, description='完了時の生成日時（ISO8601）。completed のときのみセットされることがあります。')
    stage: Optional[JobStage] = Field(default=None, description='現在のステージ詳細')
    progress: Optional[int] = Field(default=None, description='進捗率（0-100）')
    status_message: Optional[str] = Field(default=None, description='UI向けのステータスメッセージ')
    updated_at: Optional[str] = Field(default=None, description='最新更新日時（ISO8601）')
    result_lookup_key: Optional[str] = Field(default=None, description='結果取得用lookup_key')
    estimated_completion_at: Optional[str] = Field(default=None, description='終了予測時刻（ISO8601）')
    poll_after_seconds: Optional[int] = Field(default=None, description='推奨ポーリング間隔（秒）')
    error: Optional[JobError] = Field(default=None, description='失敗時のエラー情報')


class StopRequest(BaseModel):
    job_id: str = Field(description='停止対象のジョブID')
    reason: Optional[str] = Field(default=None, description='任意の停止理由（ログ用）')


class StopResponse(BaseModel):
    status: Literal['accepted', 'not_found', 'completed'] = Field(description='停止要求の結果')
    message: str = Field(description='ヒューマン向けメッセージ')
    cancelled: bool = Field(description='キャンセルフラグをセットできたか')


class KnowledgeDocumentSimpleResponse(BaseModel):
    identifier: str = Field(description='ドキュメント識別子')
    status: str = Field(description='ドキュメント状態')
    source_type: str = Field(description='ドキュメントソース種別')
    job_id: Optional[str] = Field(default=None, description='登録ジョブID')


class KnowledgeStoreResponse(BaseModel):
    identifier: str = Field(description='ナレッジストア識別子')
    name: str = Field(description='ナレッジストア名称')
    status: str = Field(description='ナレッジストア状態')
    created_at: str = Field(description='作成日時（ISO8601形式）')
    modified_at: str = Field(description='最終更新日時（ISO8601形式）')
    description: Optional[str] = Field(default=None, description='ナレッジストア説明')
    documents: List[Union['KnowledgeDocumentSimpleResponse', 'KnowledgeDocumentDetailResponse']] = Field(description='ドキュメント一覧')


class KnowledgeDocumentDetailResponse(BaseModel):
    identifier: str = Field(description='ドキュメント識別子')
    created_at: str = Field(description='作成日時（ISO8601形式）')
    modified_at: str = Field(description='最終更新日時（ISO8601形式）')
    status: str = Field(description='ドキュメント状態')
    source_type: str = Field(description='ドキュメントソース種別')
    source: str = Field(description='ドキュメントソース')
    text_source: Optional[str] = Field(default=None, description='ドキュメントテキストソース')
    job_id: Optional[str] = Field(default=None, description='登録ジョブID')
    indexer_last_error: Optional[str] = Field(default=None, description='インデクサーの最終エラーメッセージ')


class KnowledgeDocumentMutationResponse(BaseModel):
    document_identifier: str = Field(description='対象ドキュメント識別子')
    job_id: str = Field(description='インデックス処理ジョブID')
    status: str = Field(description='ドキュメント状態')
