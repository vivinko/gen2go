"""オブジェクトストレージ（S3互換API）。

MinIO等のS3互換サービスにboto3で接続する。新しい抽象クラスは作らず、
boto3クライアント/リソースの生成をここに集約している。呼び出し側は
`get_s3_client(settings)` / `get_s3_resource(settings)` を使う。

`settings`は次の属性を持つオブジェクト（core/api・core/indexerのSettings、
console-appのcore/storage_config._S3Settings）:

- S3_ENDPOINT_URL（必須）: サーバー側から接続するエンドポイント（例: http://minio:9000）
- S3_ACCESS_KEY_ID / S3_SECRET_ACCESS_KEY: 認証情報
- S3_REGION_NAME: 署名に使うリージョン（未指定なら'us-east-1'）

オブジェクトはブラウザから直接開かせず、必ずサーバー側（console-app・core/api）が
読んで返す。そのため、オブジェクトストレージを外部に公開する必要はない。

S3_ENDPOINT_URLが未設定の場合はエラーにする。
"""

from __future__ import annotations

from typing import Any

DEFAULT_REGION_NAME = 'us-east-1'


class ObjectStorageConfigError(RuntimeError):
    """オブジェクトストレージの設定が不足している。"""


def _client_kwargs(settings: Any) -> dict:
    endpoint_url = getattr(settings, 'S3_ENDPOINT_URL', None)
    if not endpoint_url:
        raise ObjectStorageConfigError(
            'S3_ENDPOINT_URL is not set. Set it to the endpoint of an S3-compatible '
            'object storage (e.g. http://minio:9000).'
        )

    from botocore.client import Config

    kwargs: dict = {
        'endpoint_url': endpoint_url,
        # MinIO等はpath-styleアドレッシングを要求することが多いため明示する。
        'config': Config(signature_version='s3v4', s3={'addressing_style': 'path'}),
        # S3互換サービスはリージョンの概念を持たないことが多いが、boto3の
        # 署名処理には値が必要なため、未指定ならダミー値を補う。
        'region_name': getattr(settings, 'S3_REGION_NAME', None) or DEFAULT_REGION_NAME,
    }
    access_key_id = getattr(settings, 'S3_ACCESS_KEY_ID', None)
    secret_access_key = getattr(settings, 'S3_SECRET_ACCESS_KEY', None)
    if access_key_id:
        kwargs['aws_access_key_id'] = access_key_id
    if secret_access_key:
        kwargs['aws_secret_access_key'] = secret_access_key
    return kwargs


def get_s3_client(settings: Any):
    """S3互換サービス向けのboto3クライアントを返す。

    Raises:
        ObjectStorageConfigError: S3_ENDPOINT_URLが未設定。
    """
    import boto3

    return boto3.client('s3', **_client_kwargs(settings))


def get_s3_resource(settings: Any):
    """S3互換サービス向けのboto3リソースを返す。

    `bucket.objects.filter(...)` のようなリソースAPIを使う呼び出し元向け。

    Raises:
        ObjectStorageConfigError: S3_ENDPOINT_URLが未設定。
    """
    import boto3

    return boto3.resource('s3', **_client_kwargs(settings))
