"""テスト用の部品。"""

import io
import re
import uuid

# ナレッジストアのベクトルのテーブル（data_ と識別子の32桁）
_VECTOR_TABLE = re.compile(r"^data_[0-9a-f]{32}$")


class FakeS3:
    """このアプリが使うS3 APIだけを持つ、メモリ上のオブジェクトストレージ。"""

    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.uploaded = self.objects
        self.deleted = []
        self.uploads = {}
        self.aborted = []
        self.content_types = {}

    def get_object(self, Bucket, Key):
        from botocore.exceptions import ClientError
        if Key not in self.objects:
            raise ClientError({'Error': {'Code': 'NoSuchKey'}}, 'GetObject')
        return {'Body': io.BytesIO(self.objects[Key])}

    def put_object(self, Bucket, Key, Body, **kwargs):
        self.objects[Key] = Body if isinstance(Body, bytes) else Body.read()

    def upload_file(self, path, bucket, key, ExtraArgs=None):
        with open(path, 'rb') as f:
            self.objects[key] = f.read()

    def upload_fileobj(self, fileobj, bucket, key, ExtraArgs=None):
        self.objects[key] = fileobj.read()
        self.content_types[key] = (ExtraArgs or {}).get('ContentType')

    def download_file(self, bucket, key, path):
        with open(path, 'wb') as f:
            f.write(self.objects[key])

    def delete_object(self, Bucket, Key):
        self.deleted.append(Key)
        self.objects.pop(Key, None)

    def create_multipart_upload(self, Bucket, Key, **kwargs):
        upload_id = str(uuid.uuid4())
        self.uploads[upload_id] = {}
        return {'UploadId': upload_id}

    def upload_part(self, Bucket, Key, UploadId, PartNumber, Body):
        self.uploads[UploadId][PartNumber] = Body
        return {'ETag': f'"etag-{PartNumber}"'}

    def complete_multipart_upload(self, Bucket, Key, UploadId, MultipartUpload):
        parts = self.uploads.pop(UploadId)
        self.objects[Key] = b''.join(parts[p['PartNumber']] for p in MultipartUpload['Parts'])

    def abort_multipart_upload(self, Bucket, Key, UploadId):
        self.uploads.pop(UploadId, None)
        self.aborted.append(Key)


class VectorDatabaseMixin:
    """ベクトル用DBの代わりに、テスト用のデータベースを使う（pgvector が必要）。

    ベクトル用DBへの書き込みは別の接続で行い、すぐに確定するため、作ったテーブルは
    テストの終わりに消す。
    """

    def setUp(self):
        super().setUp()
        from unittest import mock

        from django.db import connection

        from transfer import vector_store

        patch = mock.patch.object(vector_store, 'VECTOR_DATABASE_NAME', connection.settings_dict['NAME'])
        patch.start()
        self.addCleanup(patch.stop)
        conn = vector_store.connect()
        try:
            with conn.cursor() as cur:
                cur.execute('CREATE EXTENSION IF NOT EXISTS vector')
            conn.commit()
        finally:
            conn.close()
        self.addCleanup(self._drop_vector_tables)

    def vector_query(self, sql, params=None):
        from transfer import vector_store

        conn = vector_store.connect()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return cur.fetchall() if cur.description else None
        finally:
            conn.close()

    def _drop_vector_tables(self):
        from transfer import vector_store

        conn = vector_store.connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                for (name,) in cur.fetchall():
                    if _VECTOR_TABLE.match(name):
                        cur.execute(f'DROP TABLE public."{name}"')
            conn.commit()
        finally:
            conn.close()
