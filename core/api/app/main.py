from fastapi import FastAPI, Request, status
from routers import core, image_generation, dialogflow, uneeq, jobs, knowledge_store, logs
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from contextlib import asynccontextmanager
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
import traceback
from config import settings
from middleware.prompt_cors import PromptCORSMiddleware
from models import *
from util.log_util import get_logger, shutdown_logger
from util.data_util import *

app = FastAPI(
    title=f'{settings.BRAND_NAME} API',
    version='v1',
    summary=f'{settings.BRAND_NAME}で文章生成等を行うためのAPIです。',
    docs_url=None,
)
app.add_middleware(PromptCORSMiddleware)
app.mount('/static', StaticFiles(directory='static'), name='static')
app.include_router(core.router)
app.include_router(image_generation.router)
app.include_router(dialogflow.router)
app.include_router(uneeq.router)
app.include_router(jobs.router)
app.include_router(knowledge_store.router, prefix="/knowledge_stores")
app.include_router(logs.router, prefix="/logs")

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    shutdown_logger()

@app.exception_handler(Exception)
async def custom_exception_handler(request: Request, e: Exception):
    if isinstance(e, (StarletteHTTPException, RequestValidationError)):
        raise e
    logger = get_logger()
    logger.error(e)
    traceback.print_exc()
    return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={'detail': str(e), 'error': e.__class__.__name__})

@app.get('/', include_in_schema=False)
async def index():
    return {
        'status': 'OK'
    }

if __name__ == '__main__':
    workers = int(settings.WORKERS)
    if workers > 1:
        import subprocess
        subprocess.run([
            'gunicorn', 
            'main:app',
            '-k', 'uvicorn.workers.UvicornWorker',
            '--bind', '0.0.0.0:%s' % settings.PORT,
            '--workers', str(workers)
        ])
    else:
        import uvicorn
        uvicorn.run('main:app', host='0.0.0.0', port=int(settings.PORT), reload=True)
