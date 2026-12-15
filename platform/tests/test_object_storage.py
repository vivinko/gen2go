"""gen2go_platform.object_storage のテスト。"""

import sys
import types

import pytest

from gen2go_platform.object_storage import (
    ObjectStorageConfigError,
    get_s3_client,
    get_s3_resource,
)


class _FakeSettings:
    S3_ENDPOINT_URL = 'http://minio:9000'
    S3_ACCESS_KEY_ID = 'minioadmin'
    S3_SECRET_ACCESS_KEY = 'minio-secret'
    S3_REGION_NAME = None


@pytest.fixture
def boto3_calls(monkeypatch):
    calls = {}
    fake_boto3 = types.SimpleNamespace(
        client=lambda service, **kwargs: calls.setdefault('client', (service, kwargs)),
        resource=lambda service, **kwargs: calls.setdefault('resource', (service, kwargs)),
    )
    monkeypatch.setitem(sys.modules, 'boto3', fake_boto3)
    return calls


def test_get_s3_client_targets_endpoint_with_path_style(boto3_calls):
    get_s3_client(_FakeSettings())

    service, kwargs = boto3_calls['client']
    assert service == 's3'
    assert kwargs['endpoint_url'] == 'http://minio:9000'
    assert kwargs['aws_access_key_id'] == 'minioadmin'
    assert kwargs['aws_secret_access_key'] == 'minio-secret'
    assert kwargs['region_name'] == 'us-east-1'  # 未指定ならダミー値を補う
    assert kwargs['config'].signature_version == 's3v4'
    assert kwargs['config'].s3['addressing_style'] == 'path'


def test_get_s3_client_uses_configured_region(boto3_calls):
    settings = _FakeSettings()
    settings.S3_REGION_NAME = 'ap-northeast-1'

    get_s3_client(settings)

    assert boto3_calls['client'][1]['region_name'] == 'ap-northeast-1'


def test_missing_endpoint_raises(boto3_calls):
    # エンドポイントが未設定ならエラーにする。
    settings = _FakeSettings()
    settings.S3_ENDPOINT_URL = ''

    with pytest.raises(ObjectStorageConfigError):
        get_s3_client(settings)
    with pytest.raises(ObjectStorageConfigError):
        get_s3_resource(settings)
    assert boto3_calls == {}
