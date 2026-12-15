from pydantic_settings import BaseSettings, SettingsConfigDict
import os

class Settings(BaseSettings):
    # 埋め込み（ベクトル化）に使うプロバイダーのAPIキー。使うものだけ設定する。
    OPENAI_API_KEY: str = ''
    COHERE_API_KEY: str = ''
    S3_BUCKET_NAME: str = ''
    # 画像認識（ナレッジの画像を含むドキュメントの取り込み）で呼び出すcore/apiのURL。
    # Docker Composeではコンテナ間通信用の http://api:8080 を渡す。
    API_ROOT: str = 'http://localhost:8080'
    # S3互換オブジェクトストレージ（MinIO等）のエンドポイント。必須。
    S3_ENDPOINT_URL: str = ''
    S3_ACCESS_KEY_ID: str = ''
    S3_SECRET_ACCESS_KEY: str = ''
    S3_REGION_NAME: str = ''
    PG_HOST: str = ''
    PG_PORT: str = ''
    DEV_PG_HOST: str = ''
    DEV_PG_PORT: str = ''
    PG_USER: str = ''
    PG_PASSWORD: str = ''
    PG_DATABASE: str
    # libpqの既定値と同じ'prefer'（SSLが使えれば使い、使えなければ平文で接続する）。
    # SSL必須の環境では'require'以上を明示的に指定する。
    PG_SSLMODE: str = 'prefer'
    DEFAULT_SPLITTER: dict = {
        'splitter': 'SpacyTextSplitter',
        'splitter_options': {
            'chunk_size': 300,
            'pipeline': 'ja_core_news_sm'
        }
    }
    LONG_SPRITTER: dict = {
        'splitter': 'RecursiveCharacterTextSplitter',
        'splitter_options': {
            'chunk_size': 300,
            'chunk_overlap': 0,
            'length_function': 'len',
            'separators': ["\n\n", "\n", " ", "", "。"],
            'is_separator_regex': False
        },
    }

    model_config = SettingsConfigDict(env_file=os.path.join('.', '.env'))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.PG_HOST = os.environ.get('PG_HOST', self.DEV_PG_HOST)
        self.PG_PORT = os.environ.get('PG_PORT', self.DEV_PG_PORT)


settings = Settings()
