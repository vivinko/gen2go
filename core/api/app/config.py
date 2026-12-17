from pydantic_settings import BaseSettings, SettingsConfigDict
import os

class Settings(BaseSettings):
    # API ドキュメント（/redoc）のタイトルに使う製品名。console-appのBRAND_NAMEと揃える。
    BRAND_NAME: str = 'Gen2Go'
    # ブラウザから見たこのAPIのURL（生成画像のURLなどに使う）。未設定ならリクエストのURLから決める。
    API_ROOT: str = ''
    # LLM・検索プロバイダーのAPIキー。使うプロバイダーの分だけ設定する（未設定のプロバイダーの
    # モデルやツールを使うと、その呼び出しがエラーになる）。
    OPENAI_API_KEY: str = ''
    AZURE_OPENAI_API_KEY: str = ''
    AZURE_OPENAI_ENDPOINT: str = ''
    GOOGLE_API_KEY: str = ''
    ANTHROPIC_API_KEY: str = ''
    GROQ_API_KEY: str = ''
    COHERE_API_KEY: str = ''
    TAVILY_API_KEY: str = ''
    GOOGLE_CSE_ID: str = ''
    GOOGLE_CSE_API_KEY: str = ''
    TOKEN_COUNT_ENCODING: str = 'cl100k_base'
    # RAG検索の補助（会話の要約・クエリ拡張・再ランキング・メタデータフィルタの抽出）に使うOpenAIのモデル。
    RAG_HELPER_MODEL: str = 'gpt-6-luna'
    # 推論の強さ（none / low / medium / high など）。空なら送らない（推論モデル以外を使う場合）。
    RAG_HELPER_REASONING_EFFORT: str = 'none'
    # temperature。空なら送らない（temperatureを受け付けないモデルがあるため）。
    RAG_HELPER_TEMPERATURE: str = ''
    # CORSで常に許可するオリジン（カンマ区切り）。プロンプトごとの許可ドメインに加えて許可する。
    DEFAULT_ALLOW_ORIGINS: str = ''
    PORT: str = '8080'
    WORKERS: str = '1'
    S3_BUCKET_NAME: str = ''
    # S3互換オブジェクトストレージ（MinIO等）のエンドポイント。必須。
    S3_ENDPOINT_URL: str = ''
    S3_ACCESS_KEY_ID: str = ''
    S3_SECRET_ACCESS_KEY: str = ''
    S3_REGION_NAME: str = ''
    PG_HOST: str = ''
    PG_PORT: str = ''
    PG_USER: str = ''
    PG_PASSWORD: str = ''
    PG_DATABASE: str
    # libpqの既定値と同じ'prefer'（SSLが使えれば使い、使えなければ平文で接続する）。
    # SSL必須の環境では'require'以上を明示的に指定する。
    PG_SSLMODE: str = 'prefer'
    # console-appの管理API（%user_name/%user_emailの置き換え、SaaS機能の利用量確認）。
    # MANAGEMENT_API_KEYはconsole-appと同じ値（32文字以上）にする。
    MANAGEMENT_API_ROOT: str = 'http://localhost:8000/api'
    MANAGEMENT_API_KEY: str = ''
    # SaaS機能（SAAS_FEATURES_ENABLED=1）の無料プランの月間上限クレジット
    NO_CHARGE_PLAN_AMOUNT: str = '0'
    DEV_API_ROOT: str = ''
    DEV_PG_HOST: str = ''
    DEV_PG_PORT: str = ''
    # console-app側のSAAS_FEATURES_ENABLEDと同じ考え方。'0'（既定）の場合は
    # charge_planによる課金ゲート（NO_CHARGE_PLAN時に402を返す処理、
    # routers/core.py・routers/image_generation.py）をスキップする。
    SAAS_FEATURES_ENABLED: str = '0'
    BATCH_JOB_BUCKET_NAME: str = ''
    # 非同期の生成ジョブ（POST /{identifier}/jobs）を実行する最大回数（初回を含む）。
    # 失敗するたびに再試行し、この回数に達したらジョブを失敗（failed）にする。
    COMPUTE_JOB_MAX_ATTEMPTS: str = '3'
    TOOL_RECURSION_LIMIT: str = '40'
    IMAGE_BUCKET_NAME: str = ''

    model_config = SettingsConfigDict(env_file=os.path.join('.', '.env'))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.API_ROOT = os.environ.get('API_ROOT') or self.API_ROOT or self.DEV_API_ROOT
        self.PG_HOST = os.environ.get('PG_HOST', self.DEV_PG_HOST)
        self.PG_PORT = os.environ.get('PG_PORT', self.DEV_PG_PORT)
        if not self.IMAGE_BUCKET_NAME:
            self.IMAGE_BUCKET_NAME = self.S3_BUCKET_NAME

settings = Settings()
