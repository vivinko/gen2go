"""インデックスジョブ本体の処理ロジック。

常駐ポーリングワーカー（worker.py、PostgresIndexJobQueue経由）から呼ばれ、
payload(dict)を受け取ってインデックス処理を行う。処理中の例外はtracebackを
出力して終え、呼び出し元には再送出しない。
"""

import os
import tempfile
import traceback
import datetime
from environment.database import SessionLocal, KnowledgeStore, KnowledgeDocument
from indexer.indexer import IndexerException
from indexer.llama_index_indexer import LlamaIndexIndexer


def process_job(payload: dict) -> dict:
    source_type = payload['source_type']
    knowledge_store_identifier = payload['knowledge_store_identifier']
    job_id = payload['job_id']

    try:
        db = SessionLocal()
        store = db.query(KnowledgeStore).filter(KnowledgeStore.identifier == knowledge_store_identifier).first()
        docs = db.query(KnowledgeDocument).filter(KnowledgeDocument.knowledge_stores == store).filter(KnowledgeDocument.job_id == job_id).all()

        if len(docs) < 1:
            raise IndexerException(
                result='error',
                reason='knowledge store or job document not found'
            )

        total_count = 0
        success_count = 0
        error_count = 0
        reasons = []

        with tempfile.TemporaryDirectory() as tempdir:
            store_path = os.path.join(tempdir, str(knowledge_store_identifier))
            print('store_path:', store_path)
            job_path = os.path.join(store_path, str(job_id))
            print('job_path:', job_path)
            os.makedirs(job_path, exist_ok=True)

            indexer = LlamaIndexIndexer(store, job_id, store_path, job_path, db)

            for doc in docs:
                try:
                    total_count += 1
                    if doc.status == 'DELETE_PENDING':
                        doc.status = 'PROCESSING'
                        doc.indexer_last_error = None
                        doc.last_run_start_at = datetime.datetime.now(datetime.timezone.utc)
                        doc.last_run_end_at = None
                        db.commit()
                        indexer.delete_vector(doc)
                        status = 'DELETED'
                        doc.deleted = True
                    else:
                        doc.status = 'PROCESSING'
                        doc.indexer_last_error = None
                        doc.last_run_start_at = datetime.datetime.now(datetime.timezone.utc)
                        doc.last_run_end_at = None
                        db.commit()
                        indexer.save_vector(source_type, doc)
                        status = 'SUCCESS'

                    doc.status = status
                    doc.indexer_options = indexer.indexer_options
                    doc.indexer_last_error = None
                    doc.last_run_end_at = datetime.datetime.now(datetime.timezone.utc)
                    success_count += 1

                    if doc.status == 'DELETED':
                        # docがDELETEDの場合、親のstoreに紐付く他のdocも全て削除済みか確認し、全て削除済みならstoreも削除済みにする
                        remaining_docs = db.query(KnowledgeDocument).filter(KnowledgeDocument.knowledge_stores == store).filter(KnowledgeDocument.deleted == False).all()
                        if len(remaining_docs) == 0:
                            store.status = 'DELETED'
                            store.deleted = True
                            db.commit()

                except IndexerException as e:
                    reasons.append(e.reason)
                    status = 'ERROR'
                    doc.status = status
                    doc.indexer_last_error = '\n'.join(reasons)
                    error_count += 1

                finally:
                    db.commit()

            indexer.after_process()

        return {
            'result': status,
            'reason': reasons,
            'total_count': total_count,
            'success_count': success_count,
            'error_count': error_count,
        }

    except Exception:
        traceback.print_exc()

    finally:
        db.close()
