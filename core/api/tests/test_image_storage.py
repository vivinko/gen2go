"""生成画像の保存と読み込み（services/image_generation.py: save_image / load_image）のテスト。"""

from pathlib import Path
import io
import os
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = PROJECT_ROOT / 'app'
if str(APP_DIR) not in sys.path:
    sys.path.append(str(APP_DIR))

os.environ.setdefault('PG_DATABASE', 'gen2go')
os.environ.setdefault('S3_BUCKET_NAME', 'gen2go-knowledge')

import pytest

import services.image_generation as image_generation
from services.image_generation import IMAGE_FILENAME_PATTERN, ImageGenerationService

IDENTIFIER = '0a0719f3-e529-4527-8023-8b22801e6f3a'


class _NoSuchKey(Exception):
    response = {'Error': {'Code': 'NoSuchKey'}}


class _FakeS3:
    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[(Bucket, Key)] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise _NoSuchKey()
        body, content_type = self.objects[(Bucket, Key)]
        return {'Body': io.BytesIO(body), 'ContentType': content_type}


@pytest.fixture
def fake_s3(monkeypatch):
    s3 = _FakeS3()
    monkeypatch.setattr(image_generation, 'get_s3_client', lambda settings: s3)
    monkeypatch.setattr(image_generation.settings, 'IMAGE_BUCKET_NAME', 'images')
    return s3


def test_save_and_load_roundtrip(fake_s3):
    service = ImageGenerationService()

    filename = service.save_image(image_bytes=b'png-bytes', identifier=IDENTIFIER, content_type='image/png')

    assert IMAGE_FILENAME_PATTERN.fullmatch(filename)
    assert filename.endswith('.png')
    assert ('images', f'{IDENTIFIER}/{filename}') in fake_s3.objects
    assert service.load_image(identifier=IDENTIFIER, filename=filename) == (b'png-bytes', 'image/png')


def test_filenames_are_random(fake_s3):
    service = ImageGenerationService()

    first = service.save_image(image_bytes=b'a', identifier=IDENTIFIER)
    second = service.save_image(image_bytes=b'b', identifier=IDENTIFIER)

    assert first != second


def test_load_missing_image_returns_none(fake_s3):
    assert ImageGenerationService().load_image(identifier=IDENTIFIER, filename='0' * 32 + '.png') is None


@pytest.mark.parametrize('filename', [
    '../secret.png',
    'abc.png',
    '0' * 32 + '.txt',
    '0' * 32 + '.png/../x',
    '',
])
def test_load_rejects_unexpected_filenames(fake_s3, filename):
    # save_imageが付ける形以外のファイル名は、ストレージを見に行かずにNoneを返す
    fake_s3.objects[('images', f'{IDENTIFIER}/{filename}')] = (b'x', 'image/png')

    assert ImageGenerationService().load_image(identifier=IDENTIFIER, filename=filename) is None
