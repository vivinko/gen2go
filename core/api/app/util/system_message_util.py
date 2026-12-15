from __future__ import annotations

import re
from datetime import datetime as dt
from typing import Optional

import pytz
import requests
from fastapi import HTTPException, status
from langchain_core.prompts import ChatPromptTemplate

from config import settings


def render_system_message(
    *,
    prompt,
    query,
    on_error: str = 'raise',
    logger=None,
) -> Optional[str]:
    """
    Expand macros / parameters in prompt.system_message.

    on_error:
      - 'raise' (default): raise HTTPException on recoverable errors (behavior used in core.generate)
      - 'log': log a warning and return the unrendered system_message (used in deep_research)
      - 'ignore': swallow errors and return the unrendered system_message
    """
    system_message = getattr(prompt, 'system_message', None)
    if not system_message:
        return system_message

    system_params = {} if query.system_params is None else dict(query.system_params)
    pattern = re.compile(r'\{(.*?)\}')
    matches = pattern.findall(system_message)
    user_keys = None

    for match in matches:
        items = match.split(':')
        system_message = system_message.replace(f'{{{match}}}', f'{{{items[0]}}}')
        try:
            if items[0] == '%today':
                jst = pytz.timezone('Asia/Tokyo')
                system_params['%today'] = dt.now(jst).strftime('%Y-%m-%d')
            elif items[0] == '%now':
                jst = pytz.timezone('Asia/Tokyo')
                system_params['%now'] = dt.now(jst).strftime('%Y-%m-%d %H:%M:%S')
            elif items[0] in ('%user_name', '%user_email') and query.user_key is not None:
                if user_keys is None:
                    url = f'{settings.MANAGEMENT_API_ROOT}/group_user_keys.json'
                    res = requests.post(
                        url,
                        headers={
                            'Content-Type': 'application/json',
                            'x-api-key': settings.MANAGEMENT_API_KEY,
                        },
                        json={'group_id': prompt.auth_group.id},
                    )
                    if res.status_code == 200:
                        user_keys = res.json()
                    else:
                        raise HTTPException(
                            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                            detail='Get user name error',
                        )
                if user_keys is not None:
                    if items[0] == '%user_name':
                        system_params['%user_name'] = user_keys.get(query.user_key, {}).get('username', 'Unknown User')
                    elif items[0] == '%user_email':
                        system_params['%user_email'] = user_keys.get(query.user_key, {}).get('email', 'Unknown User')
        except Exception as exc:
            if on_error == 'raise':
                if isinstance(exc, HTTPException):
                    raise
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=str(exc),
                )
            if logger:
                logger.warning('render_system_message: %s', exc)
            if on_error not in ('log', 'ignore'):
                if logger:
                    logger.warning('render_system_message: unknown on_error=%s, defaulting to ignore', on_error)
            # fall through and return raw message
            return system_message

    try:
        system_message_template = ChatPromptTemplate.from_template(system_message)
        return system_message_template.invoke(system_params).messages[0].content
    except Exception as exc:
        if on_error == 'raise':
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            )
        if logger:
            logger.warning('render_system_message template error: %s', exc)
        return system_message
