"""オブジェクトストレージ（S3互換API）関連の設定値の取得をこのモジュールに集約する。

値はすべて環境変数から読む。
"""

import os

from gen2go_platform.object_storage import get_s3_client as _get_s3_client


class _S3Settings:
    """gen2go_platform.object_storage.get_s3_client() が要求する属性を
    Django設定ではなく環境変数から直接読む軽量な入れ物。console-app(Django)には
    core/api・core/indexerのようなSettingsクラスが存在しないため。
    """
    S3_ENDPOINT_URL = os.environ.get('S3_ENDPOINT_URL', '')
    S3_ACCESS_KEY_ID = os.environ.get('S3_ACCESS_KEY_ID', '')
    S3_SECRET_ACCESS_KEY = os.environ.get('S3_SECRET_ACCESS_KEY', '')
    S3_REGION_NAME = os.environ.get('S3_REGION_NAME', '')


def get_s3_client():
    """S3互換サービス（MinIO等）向けのboto3クライアントを返す。"""
    return _get_s3_client(_S3Settings())


def get_indexer_s3_bucket_name() -> str:
    """ナレッジドキュメントを保存するバケット名（環境変数INDEXER_S3_BUCKET_NAME）。

    未設定の場合は例外を送出する。
    """
    value = os.environ.get('INDEXER_S3_BUCKET_NAME', '')
    if not value:
        raise RuntimeError('INDEXER_S3_BUCKET_NAME is not set')
    return value
