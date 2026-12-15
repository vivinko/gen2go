"""生成ジョブ本体の処理ロジック。

常駐ポーリングワーカー（worker_daemon.py、PostgresComputeJobQueue経由）から呼ばれ、
job_id/identifier/s3_bucket/s3_keyを受け取ってジョブを実行する。
"""

import json
from sqlalchemy.orm import Session

from config import settings
from database import SessionLocal
from models import GenerateQuery
from routers.core import generate
from util.model_util import ModelUtil
from util.rag_util import RagUtil
from util.log_util import LogUtil
from util.tool_util import ToolUtil
from gen2go_platform.object_storage import get_s3_client


class FakeRequest:
    def __init__(self, identifier: str):
        self.headers = {'Origin': 'batch://internal'}
        self.path_params = {'identifier': identifier}


async def run_job(job_id: str, identifier: str, s3_bucket: str, s3_key: str) -> None:
    print(f'Running job {job_id} for prompt {identifier} from s3://{s3_bucket}/{s3_key}')

    s3 = get_s3_client(settings)
    obj = s3.get_object(Bucket=s3_bucket, Key=s3_key)
    data = json.loads(obj['Body'].read().decode('utf-8'))

    # 強制的に非ストリーミング
    data['streaming'] = False
    if not data.get('lookup_key'):
        data['lookup_key'] = job_id

    query = GenerateQuery(**data)

    # 依存の手動注入（FastAPI外実行）
    db: Session = SessionLocal()
    try:
        log_util = LogUtil(db=db)
        model_util = ModelUtil(log_util=log_util)
        rag_util = RagUtil(log_util=log_util)
        tool_util = ToolUtil(model_util=model_util, rag_util=rag_util, log_util=log_util, db=db)
        req = FakeRequest(identifier)

        # x_api_keyは不要（OriginでCORS分岐を通過させる）
        await generate(
            request=req,
            query=query,
            identifier=identifier,
            x_api_key=None,
            db=db,
            model_util=model_util,
            rag_util=rag_util,
            log_util=log_util,
            tool_util=tool_util,
            forward_call=False,
        )
    finally:
        try:
            db.commit()
        except Exception:
            pass
        db.close()
