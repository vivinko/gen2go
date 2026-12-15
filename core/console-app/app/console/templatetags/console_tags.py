from typing import Optional
from django.template import Library
from django.utils.safestring import mark_safe
from django.urls import reverse
from decimal import Decimal
import os
from ..models import *
from ..consts import *
from accounts.utils import *

register = Library()

@register.filter(name='get_log_item')
def get_log_item(value, key):
    if type(value) == dict:
        if key in value:
            return value[key]
        return ''
    else:
        if key == 'page_content':
            return value
        return ''
    
@register.filter(name='get_source')
def get_source(context_doc):
    # ひとまずsourceとtitleがあれば取る
    source: Optional[str] = context_doc.get('source', None)
    title: Optional[str] = context_doc.get('title', None)

    # ページ文字列を作る
    page_text = ''
    page_label: Optional[str] = context_doc.get('page_label', None)
    if page_label:
        page_text = f'　{page_label}ページ'

    # score文字列を作る
    score_text = ''
    score: Optional[Decimal] = context_doc.get('score', None)
    if score:
        formatted_score = format(score, '1.2')
        score_text = f'　（Score: {formatted_score}）'

    # knowledge_document_identifierがあるか？
    doc_identifier = context_doc.get('knowledge_document_identifier', None)
    if doc_identifier is None and source:
        # なくても、sourceから取れるかもしれない
        basename = os.path.basename(source)
        (doc_identifier, ext) = os.path.splitext(basename)

    # knowledge_document_identifierがあればできること
    if doc_identifier:
        try:
            doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
            if doc:
                if not title:
                    if doc.source_type == 'FILE':
                        title = doc.text_source
                    elif doc.source is not None and doc.source != '':
                        title = doc.source
                    elif doc.text_source is not None and doc.text_source != '':
                        title = doc.text_source[0:30] + '...'
                source = reverse('console:knowledge_document_update', kwargs={'store_identifier': doc.knowledge_store.identifier, 'doc_identifier': doc.identifier})
                return mark_safe(f'<a href="{source}" target="_blank">{title}</a>{page_text}{score_text}')
        except Exception:
            pass

    # urlがあればできる
    url: str = context_doc.get('url', None)
    if url and title:
        return mark_safe(f'<a href="{source}" target="_blank">{title}</a>{page_text}{score_text}')

    if source and title:
        if source.startswith('http'):
            return mark_safe(f'<a href="{source}" target="_blank">{title}</a>{page_text}{score_text}')

    return ''
