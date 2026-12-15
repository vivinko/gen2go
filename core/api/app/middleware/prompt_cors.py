from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import JSONResponse
from uuid import UUID
from config import settings
from database import SessionLocal, Prompt

class PromptCORSMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint):
        allow_origins = []
        for allow_origin in settings.DEFAULT_ALLOW_ORIGINS.split(','):
            if allow_origin.strip():
                allow_origins.append(allow_origin.strip().rstrip('/'))
        path_items = request.url.path.split('/')
        if len(path_items) < 3:
            return await call_next(request)

        identifier = path_items[1]
        if identifier in {'static', 'knowledge_stores', 'logs'}:
            return await call_next(request)

        try:
            identifier_uuid = UUID(identifier)
        except ValueError:
            return JSONResponse(content={'detail': 'Invalid identifier'}, status_code=400)

        db = SessionLocal()
        prompt = db.query(Prompt).filter(Prompt.identifier == identifier_uuid).first()
        if prompt is None:
            db.close()
            return JSONResponse(content={'detail': 'Prompt not found'}, status_code=404)
        for allow_origin in (prompt.allow_origins or '').split('\n'):
            if allow_origin != '':
                allow_origin = allow_origin.strip()
                if allow_origin[-1] == '/':
                    allow_origin = allow_origin[:-1]
                allow_origins.append(allow_origin)
        db.close()

        origin = request.headers.get('Origin')
        if origin is not None:
            if origin in allow_origins:
                if request.method == 'OPTIONS':
                    response = Response()
                else:
                    response = await call_next(request)

                response.headers['Access-Control-Allow-Origin'] = origin
                response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
                response.headers['Access-Control-Allow-Headers'] = '*'
            else:
                response = JSONResponse(content={'detail': 'Origin %s not allowed' % origin}, status_code=403)
        else:
            response = await call_next(request)
        
        return response
