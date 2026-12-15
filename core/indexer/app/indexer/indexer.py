from abc import abstractmethod
from typing import Optional
import traceback
import os
from botocore.exceptions import ClientError
import openai
from chardet.universaldetector import UniversalDetector
from environment.database import KnowledgeStore, KnowledgeDocument
from environment.config import settings
from gen2go_platform.object_storage import get_s3_client, get_s3_resource

# 現在サポートしているインデクサ実装は llama-index (pgvector) のみ
INDEXER_MODE = 'llama-index'

class Indexer(object):
    def __init__(self, store: KnowledgeStore, job_id: str, store_path: str, job_path: str, db) -> None:
        store.indexer_mode = INDEXER_MODE
        self.store = store
        self.job_id = job_id
        self.store_path = store_path
        self.job_path = job_path
        self.db = db
        self.indexer_options = {
            'indexer': INDEXER_MODE
        }
        self.s3 = get_s3_client(settings)
        self.s3_resource = get_s3_resource(settings)
        openai.api_key = settings.OPENAI_API_KEY

    def save_vector(self, source_type: str, doc: KnowledgeDocument):
        try:
            # 各ドキュメント処理ごとに indexer_options を初期化
            self.indexer_options = {
                'indexer': INDEXER_MODE
            }
            if source_type == 'TEXT':
                return self.save_vector_text(doc)
            if source_type == 'URL':
                return self.save_vector_url(doc)
            if source_type == 'SITEMAP':
                return self.save_vector_sitemap(doc)
            if source_type == 'CSV':
                object_path = os.path.join(str(self.store.identifier), str(doc.identifier), doc.source)
                file_path = os.path.join(self.job_path, doc.source)
                self.s3.download_file(settings.S3_BUCKET_NAME, object_path, file_path)
                char_code = None
                with open(file_path, 'rb') as f:
                    detector = UniversalDetector()
                    for line in f:
                        detector.feed(line)
                        if detector. done:
                            break
                    detector.close()
                    char_code = detector.result
                print(char_code)
                if char_code is None:
                    raise IndexerException(
                        result='error',
                        reason='charset not detected'
                    )
                if char_code != 'UTF-8':
                    with open(file_path, 'r', encoding=char_code['encoding']) as f:
                        content = f.read()
                    with open(file_path, 'w', encoding='UTF-8') as f:
                        f.write(content)
                return self.save_vector_csv(doc, file_path)
            if source_type == 'FILE' or source_type == 'IMAGE_DOC':
                object_path = os.path.join(str(self.store.identifier), str(doc.identifier), doc.source)
                file_path = os.path.join(self.job_path, doc.source)
                (basename, ext) = os.path.splitext(doc.source)
                print('document source path:', object_path, basename, ext)

                # 旧パス対応
                try:
                    self.s3.download_file(settings.S3_BUCKET_NAME, object_path, file_path)
                except ClientError:
                    traceback.print_exc()
                    try:
                        object_path = os.path.join(str(self.store.identifier), self.job_id, doc.source)
                        self.s3.download_file(settings.S3_BUCKET_NAME, object_path, file_path)
                    except Exception as e:
                        traceback.print_exc()
                        raise IndexerException(
                            result='error',
                            reason=f's3 object `{object_path}` file path `{file_path}` not found error'
                        )
                
                if source_type == 'IMAGE_DOC':
                    return self.save_vector_image_doc(doc, file_path)
                            
                return self.save_vector_file(doc, file_path)
        except IndexerException as e:
            raise e
        except Exception as e:
            traceback.print_exc()
            raise IndexerException(
                result='error',
                reason=str(e)
            )
        
    def delete_vector(self, doc: KnowledgeDocument):
        vector_data_path = os.path.join(str(self.store.identifier), str(doc.identifier)) + '/'
        print('delete vector_data_path:', vector_data_path)
        try:
            bucket = self.s3_resource.Bucket(settings.S3_BUCKET_NAME)
            objects_to_delete = []
            for obj in bucket.objects.filter(Prefix=vector_data_path):
                objects_to_delete.append({'Key': obj.key})
            print(objects_to_delete)
            if objects_to_delete:
                bucket.delete_objects(
                    Delete={
                        'Objects': objects_to_delete
                    }
                )
        except ClientError as e:
            error_code = e.response['Error']['Code']
            if error_code == 'NoSuchKey':
                print(f'The file {vector_data_path} does not exist in {settings.S3_BUCKET_NAME}')
                raise IndexerException(
                    result='error',
                    reason=f'The file {vector_data_path} does not exist in {settings.S3_BUCKET_NAME}'
                )
            else:
                raise IndexerException(
                    result='error',
                    reason=e
                )
            
    def after_process(self):
        return True

    @abstractmethod
    def save_vector_text(self, doc: KnowledgeDocument):
        pass

    @abstractmethod
    def save_vector_url(self, doc: KnowledgeDocument):
        pass

    @abstractmethod
    def save_vector_sitemap(self, doc: KnowledgeDocument):
        pass

    @abstractmethod
    def save_vector_csv(self, doc: KnowledgeDocument, file_path: str):
        pass

    @abstractmethod
    def save_vector_file(self, doc: KnowledgeDocument, file_path: str):
        pass


class IndexerException(Exception):
    def __init__(self, result: str, reason: Optional[str], *args: object) -> None:
        super().__init__(*args)
        self.result = result
        self.reason = reason
