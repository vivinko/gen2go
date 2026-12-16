from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict
import os

class Settings(BaseSettings):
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
    OPENAI_API_KEY: str = Field(default="", validation_alias="openai_api_key")
    # チャット分析に使うOpenAIのモデル。
    CHAT_ANALYTICS_MODEL: str = Field(default="gpt-6-luna", validation_alias="chat_analytics_model")
    # 推論の強さ（none / low / medium / high など）。空なら送らない（推論モデル以外を使う場合）。
    CHAT_ANALYTICS_REASONING_EFFORT: str = "none"
    # temperature。空なら送らない（temperatureを受け付けないモデルがあるため）。
    CHAT_ANALYTICS_TEMPERATURE: str = ""
    # core/apiのSAAS_FEATURES_ENABLEDと同じ考え方。'1'のときだけ、チャット分析の対象を
    # 請求プランで絞り込む（dispatcher.py）。
    SAAS_FEATURES_ENABLED: str = '0'

    model_config = SettingsConfigDict(env_file=os.path.join('.', '.env'))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.PG_HOST = os.environ.get('PG_HOST', self.DEV_PG_HOST)
        self.PG_PORT = os.environ.get('PG_PORT', self.DEV_PG_PORT)


settings = Settings()
