from typing import Optional
from django.template import Library
import pytz
from django.utils.dateparse import parse_datetime
from django.utils.timezone import is_naive, make_aware
from django.utils.safestring import mark_safe
import markdown
from console.models import *
from core.consts import *
from accounts.utils import *

register = Library()

@register.filter(name='get_label')
def get_label(value, arg, default=''):
    if arg in value:
        return value[arg]['label']
    return default

@register.filter(name='get_name')
def get_name(value, items):
    return items.get(value, '-')

@register.filter(name='get_item')
def get_item(value, key):
    if type(value) == dict:
        return value.get(key, '')
    return ''

@register.filter(name='get_choiced_name')
def get_choiced_name(value, choices):
    for choice in choices:
        if choice[0] == value:
            return choice[1]
    return ''

@register.filter(name='badge')
def badge(value):
    if type(value) == bool:
        if value:
            return mark_safe('<h6><span class="badge %s">%s</span></h6>' % ('bg-success', '有効'))
        else:
            return mark_safe('<h6><span class="badge %s">%s</span></h6>' % ('bg-light', '無効'))
    else:
        badge = STATUS_BADGE[value]
        if badge:
            return mark_safe('<h6><span class="badge %s">%s</span></h6>' % (badge['cls'], badge['label']))
    return mark_safe(f'<h6><span class="badge bg-light text-body">{value}</span></h6>')

@register.filter(name='to_jst')
def to_jst(value):
    dt = parse_datetime(value)
    if is_naive(dt):
        dt = make_aware(dt, pytz.utc)
    jst_tz = pytz.timezone('Asia/Tokyo')
    dt_jst = dt.astimezone(jst_tz)
    return dt_jst.strftime('%Y/%m/%d %H:%M:%S')

@register.filter(name='get_value')
def get_value(value):
    if type(value) is list:
        return value[0]
    return value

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
    
@register.filter(name='format_units')
def format_units(value):
    return format(value, ',')

@register.filter
def zip_lists(a, b):
    """2つのリストをzipで結合する"""
    try:
        return zip(a, b)
    except TypeError:
        return []
    
@register.filter(name='markdown_to_html')
def markdown_to_html(value):
    # Enable GitHub-style tables so Markdown "|" syntax renders to HTML <table>.
    return markdown.markdown(value, extensions=["tables"])
