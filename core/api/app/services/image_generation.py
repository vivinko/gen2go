from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Optional, Tuple
from uuid import uuid4
from openai import OpenAI
import requests
from google import genai

from config import settings
from gen2go_platform.object_storage import get_s3_client


_OPENAI_ALLOWED_SIZES = {
    '1024x1024',
    '1536x1024',
    '1024x1536',
}

_ASPECT_RATIO_TO_OPENAI_SIZE = {
    '1:1': '1024x1024',
    '16:9': '1536x1024',
    '9:16': '1024x1536',
    '4:3': '1536x1024',
    '3:4': '1024x1536',
}

_DEFAULT_SIZE = '1024x1024'

# 生成画像のファイル名（save_imageが付ける名前）
IMAGE_FILENAME_PATTERN = re.compile(r'[0-9a-f]{32}\.(png|jpg|webp|gif|bin)')
_OPENAI_RESPONSES_IMAGE_MODELS = {
    'gpt-image-1',
}


@dataclass
class ImageGenerationResult:
    image_bytes: bytes
    size: Optional[str] = None
    aspect_ratio: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    mime_type: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    usage: Optional[dict] = None


class ImageGenerationService:
    def __init__(self, logger=None) -> None:
        self.logger = logger

    def generate(
        self,
        *,
        provider: str,
        model: str,
        prompt: str,
        size: Optional[str] = None,
        aspect_ratio: Optional[str] = None,
        api_key: Optional[str] = None,
        user_key: Optional[str] = None,
    ) -> ImageGenerationResult:
        provider = (provider or '').upper()
        if provider == 'GOOGLE':
            return self._generate_google(
                model=model,
                prompt=prompt,
                size=size,
                aspect_ratio=aspect_ratio,
                api_key=api_key,
            )
        if provider in ('OPENAI',):
            return self._generate_openai(
                model=model,
                prompt=prompt,
                size=size,
                aspect_ratio=aspect_ratio,
                api_key=api_key,
                user_key=user_key,
            )
        raise ValueError(f'Unsupported image provider: {provider}')

    def save_image(
        self,
        *,
        image_bytes: bytes,
        identifier: str,
        content_type: str = 'image/png',
    ) -> str:
        """生成画像をオブジェクトストレージに保存し、ファイル名（`<32桁のhex>.<拡張子>`）を返す。

        オブジェクトのキーは `<identifier>/<ファイル名>`。ファイル名はランダムなので、
        画像のURL（`/{identifier}/images/{ファイル名}`）を知っている人だけが画像を開ける。
        """
        bucket = _image_bucket()
        ext = _content_type_to_ext(content_type)
        filename = f'{uuid4().hex}.{ext}'
        get_s3_client(settings).put_object(
            Bucket=bucket,
            Key=f'{identifier}/{filename}',
            Body=image_bytes,
            ContentType=content_type,
        )
        return filename

    def load_image(self, *, identifier: str, filename: str) -> Optional[Tuple[bytes, str]]:
        """保存した生成画像を読む。見つからなければNoneを返す。"""
        if not IMAGE_FILENAME_PATTERN.fullmatch(filename or ''):
            return None
        try:
            obj = get_s3_client(settings).get_object(Bucket=_image_bucket(), Key=f'{identifier}/{filename}')
        except Exception as e:
            code = getattr(e, 'response', {}).get('Error', {}).get('Code')
            if code in ('NoSuchKey', '404', 'NotFound'):
                return None
            raise
        content_type = obj.get('ContentType') or _ext_to_content_type(filename.rsplit('.', 1)[-1])
        return obj['Body'].read(), content_type

    def _generate_openai(
        self,
        *,
        model: str,
        prompt: str,
        size: Optional[str],
        aspect_ratio: Optional[str],
        api_key: Optional[str],
        user_key: Optional[str],
    ) -> ImageGenerationResult:
        resolved_size = self._resolve_openai_size(size=size, aspect_ratio=aspect_ratio)
        client = OpenAI(api_key=api_key)
        response = None
        usage = None
        if model in _OPENAI_RESPONSES_IMAGE_MODELS:
            try:
                response = client.responses.create(
                    model=model,
                    input=prompt,
                    tools=[{
                        'type': 'image_generation',
                        'size': resolved_size,
                    }],
                )
                usage = getattr(response, 'usage', None)
                image_bytes = _extract_openai_responses_image_bytes(response)
                mime_type = 'image/png'
            except Exception as exc:
                if self.logger:
                    self.logger.exception('OpenAI responses image error: %s', exc)
                    try:
                        self.logger.error('OpenAI error detail: %s', getattr(exc, 'response', None))
                    except Exception:
                        pass
                raise
        else:
            try:
                response = client.images.generate(
                    model=model,
                    prompt=prompt,
                    size=resolved_size,
                    user=user_key,
                )
                usage = getattr(response, 'usage', None)
                image_bytes, mime_type = _extract_openai_image_bytes(response)
            except Exception as exc:
                if self.logger:
                    self.logger.exception('OpenAI image generate error: %s', exc)
                    try:
                        self.logger.error('OpenAI error detail: %s', getattr(exc, 'response', None))
                    except Exception:
                        pass
                raise
        input_tokens, output_tokens, total_tokens, usage_dict = _parse_usage(usage)
        return ImageGenerationResult(
            image_bytes=image_bytes,
            size=resolved_size,
            aspect_ratio=aspect_ratio,
            provider='OPENAI',
            model=model,
            mime_type=mime_type,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            usage=usage_dict,
        )

    def _generate_google(
        self,
        *,
        model: str,
        prompt: str,
        size: Optional[str],
        aspect_ratio: Optional[str],
        api_key: Optional[str],
    ) -> ImageGenerationResult:
        client = genai.Client(api_key=api_key) if api_key else genai.Client()
        full_prompt = _augment_prompt(prompt, size=size, aspect_ratio=aspect_ratio)
        try:
            response = client.models.generate_content(model=model, contents=full_prompt)
        except Exception as exc:
            if self.logger:
                self.logger.exception('Google image generate error: %s', exc)
                try:
                    self.logger.error('Google error detail: %s', getattr(exc, 'response', None))
                except Exception:
                    pass
            raise
        usage = getattr(response, 'usage_metadata', None)
        input_tokens, output_tokens, total_tokens, usage_dict = _parse_usage(usage)
        image_bytes, mime_type = _extract_google_image_bytes(response)
        return ImageGenerationResult(
            image_bytes=image_bytes,
            size=size,
            aspect_ratio=aspect_ratio,
            provider='GOOGLE',
            model=model,
            mime_type=mime_type,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            usage=usage_dict,
        )

    def _resolve_openai_size(self, *, size: Optional[str], aspect_ratio: Optional[str]) -> str:
        if size and size in _OPENAI_ALLOWED_SIZES:
            return size
        if size and size not in _OPENAI_ALLOWED_SIZES:
            if self.logger:
                self.logger.warning('Unsupported size for OpenAI image model: %s', size)
        if aspect_ratio:
            mapped = _ASPECT_RATIO_TO_OPENAI_SIZE.get(aspect_ratio)
            if mapped:
                return mapped
        return _DEFAULT_SIZE


def _augment_prompt(prompt: str, *, size: Optional[str], aspect_ratio: Optional[str]) -> str:
    suffix = []
    if size:
        suffix.append(f'Image size: {size}.')
    if aspect_ratio:
        suffix.append(f'Aspect ratio: {aspect_ratio}.')
    if not suffix:
        return prompt
    return f'{prompt}\n\n' + ' '.join(suffix)


def _extract_google_image_bytes(response) -> Tuple[bytes, str]:
    parts = getattr(response, 'parts', None)
    if not parts:
        candidates = getattr(response, 'candidates', None) or []
        if candidates:
            content = getattr(candidates[0], 'content', None)
            parts = getattr(content, 'parts', None) if content else None
    if not parts:
        raise ValueError('No image parts found in Google response')
    for part in parts:
        inline_data = getattr(part, 'inline_data', None)
        if not inline_data:
            continue
        data = getattr(inline_data, 'data', None)
        mime_type = getattr(inline_data, 'mime_type', None) or 'image/png'
        if data is None:
            continue
        if isinstance(data, bytes):
            return data, mime_type
        if isinstance(data, str):
            return base64.b64decode(data), mime_type
    raise ValueError('No image bytes found in Google response')


def _extract_openai_image_bytes(response) -> Tuple[bytes, str]:
    data_list = getattr(response, 'data', None) or []
    if not data_list:
        raise ValueError('No image data found in OpenAI response')
    first = data_list[0]
    b64_image = getattr(first, 'b64_json', None)
    if b64_image:
        return base64.b64decode(b64_image), 'image/png'
    url = getattr(first, 'url', None)
    if url:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        mime_type = resp.headers.get('Content-Type') or 'image/png'
        return resp.content, mime_type
    raise ValueError('OpenAI response has no b64_json or url')


def _extract_openai_responses_image_bytes(response) -> bytes:
    output = getattr(response, 'output', None) or []
    for item in output:
        if getattr(item, 'type', None) == 'image_generation_call':
            result = getattr(item, 'result', None)
            if isinstance(result, str) and result:
                return base64.b64decode(result)
    raise ValueError('OpenAI responses output has no image_generation_call result')


def _content_type_to_ext(content_type: Optional[str]) -> str:
    if not content_type:
        return 'png'
    lowered = content_type.lower()
    if 'jpeg' in lowered or 'jpg' in lowered:
        return 'jpg'
    if 'webp' in lowered:
        return 'webp'
    if 'gif' in lowered:
        return 'gif'
    if 'png' in lowered:
        return 'png'
    return 'bin'


_EXT_TO_CONTENT_TYPE = {
    'png': 'image/png',
    'jpg': 'image/jpeg',
    'webp': 'image/webp',
    'gif': 'image/gif',
}


def _ext_to_content_type(ext: str) -> str:
    return _EXT_TO_CONTENT_TYPE.get(ext, 'application/octet-stream')


def _image_bucket() -> str:
    bucket = settings.IMAGE_BUCKET_NAME
    if not bucket:
        raise ValueError('IMAGE_BUCKET_NAME is not configured')
    return bucket


def _parse_usage(usage):
    if usage is None:
        return None, None, None, None
    usage_dict = _usage_to_dict(usage)
    input_tokens = None
    output_tokens = None
    total_tokens = None
    if usage_dict:
        input_tokens = usage_dict.get('prompt_tokens') or usage_dict.get('input_tokens') or usage_dict.get('prompt_token_count')
        output_tokens = usage_dict.get('completion_tokens') or usage_dict.get('output_tokens') or usage_dict.get('candidates_token_count')
        total_tokens = usage_dict.get('total_tokens') or usage_dict.get('total_token_count')
    return input_tokens, output_tokens, total_tokens, usage_dict


def _usage_to_dict(usage):
    if isinstance(usage, dict):
        return usage
    if hasattr(usage, 'model_dump'):
        try:
            return usage.model_dump()
        except Exception:
            return None
    if hasattr(usage, 'dict'):
        try:
            return usage.dict()
        except Exception:
            return None
    return None
