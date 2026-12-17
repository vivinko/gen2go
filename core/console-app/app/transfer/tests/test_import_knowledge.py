"""インポートした、ナレッジストアの元のファイルとベクトルの取り込み（knowledge.py）のテスト。

データベース（pgvector）を使う。
"""

import io
import json
import uuid
from unittest import mock

from console.models import AIModel, KnowledgeDocument, KnowledgeStore
from gen2go_platform.japanese_search import vector_table_name
from transfer.exporter import VectorRow
from transfer.knowledge import KnowledgeImporter
from transfer.reader import ExportReader
from transfer.tests.helpers import VectorDatabaseMixin
from transfer.tests.test_import import _ImportFixture


class KnowledgeImportTests(VectorDatabaseMixin, _ImportFixture):
    def setUp(self):
        super().setUp()
        self.queued = []
        pdf = str(self.pdf.identifier)
        self.vector_rows = [
            VectorRow('n1', '就業規則の本文', self._metadata(pdf, 1), [0.5, 0.25, -1.0]),
            VectorRow('n2', '二つ目の段落', self._metadata(pdf, 1), [0.0, 1.0, 0.0]),
            VectorRow('n3', 'メタデータなし', {}, [0.0, 0.0, 1.0]),
        ]

    def _metadata(self, document_identifier, number):
        ref = f'{document_identifier}_{number}'
        return {
            'knowledge_document_identifier': document_identifier,
            'file_name': f'{document_identifier}.pdf',
            'ref_doc_id': ref, 'doc_id': ref, 'document_id': ref,
            '_node_content': json.dumps({'relationships': {'1': {'node_id': ref}}, 'metadata': {'knowledge_document_identifier': document_identifier}}),
        }

    def enqueue(self, store_identifier, source_type, job_id):
        self.queued.append((store_identifier, source_type, job_id))
        return True

    def import_all(self, data):
        result = self.run_import(data)
        with ExportReader(io.BytesIO(data)) as reader:
            KnowledgeImporter(reader, result, s3=self.s3, bucket='bucket', enqueue=self.enqueue).run()
        return result

    def vectors(self, store_identifier):
        return self.vector_query(
            f'SELECT node_id, text, metadata_, embedding::real[], text_search_tsv::text '
            f'FROM public."{vector_table_name(store_identifier)}" ORDER BY id'
        )

    def test_vectors_and_files_are_imported_as_is(self):
        data = self.zip_bytes()
        store_id, pdf_id = str(self.store.identifier), str(self.pdf.identifier)
        self.remove_source_data()
        self.s3.objects.clear()
        result = self.import_all(data)

        self.assertEqual(self.s3.objects[f'{store_id}/{pdf_id}/{pdf_id}.pdf'], b'%PDF-test')
        self.assertEqual(self.s3.content_types[f'{store_id}/{pdf_id}/{pdf_id}.pdf'], 'application/pdf')
        rows = self.vectors(store_id)
        self.assertEqual([r[0] for r in rows], ['n1', 'n2'])
        self.assertEqual(rows[0][2]['ref_doc_id'], f'{pdf_id}_1')
        self.assertEqual(rows[0][3], [0.5, 0.25, -1.0])
        # 'japanese' のストアは、全文検索の列が2文字ずつに区切られる
        self.assertIn("'規則'", rows[0][4])
        self.assertEqual(result.counts['vectors'], 2)
        self.assertEqual(result.counts['knowledge_files'], 1)
        self.assertEqual(result.counts['documents_queued'], 0)
        self.assertEqual(self.queued, [])
        self.assertEqual(KnowledgeDocument.objects.get(identifier=pdf_id).status, 'SUCCESS')

        # indexer（PGVectorStore）が作るものと同じインデックスがある
        suffix = vector_table_name(store_id)[5:]
        indexes = {r[0] for r in self.vector_query('SELECT indexname FROM pg_indexes WHERE tablename = %s', (vector_table_name(store_id),))}
        self.assertTrue({f'{suffix}_idx', f'{suffix}_idx_1'} <= indexes)

    def test_remapped_document_identifiers_are_rewritten_in_metadata(self):
        data = self.zip_bytes()
        result = self.import_all(data)  # 同じ環境に取り込むので、識別子は振り直される
        old_pdf = str(self.pdf.identifier)
        new_store = result.store_ids[str(self.store.identifier)]
        new_pdf = result.document_ids[old_pdf]
        self.assertNotEqual(new_pdf, old_pdf)

        self.assertIn(f'{new_store}/{new_pdf}/{old_pdf}.pdf', self.s3.objects)
        metadata = self.vectors(new_store)[0][2]
        self.assertEqual(metadata['knowledge_document_identifier'], new_pdf)
        self.assertEqual(metadata['ref_doc_id'], f'{new_pdf}_1')
        self.assertNotIn(old_pdf, metadata['_node_content'])
        self.assertIn(new_pdf, metadata['_node_content'])
        # ファイル名（文書を登録したときの保存名）は変えない
        self.assertEqual(metadata['file_name'], f'{old_pdf}.pdf')

    def test_store_without_matching_embedding_model_is_rebuilt(self):
        KnowledgeDocument.objects.filter(pk=self.pdf.pk).update(indexer_options={'node_count': 2})
        data = self.zip_bytes()
        store_id = str(self.store.identifier)
        self.remove_source_data()
        AIModel.objects.filter(pk=self.embedding.pk).update(enabled=False)
        AIModel.objects.create(
            ai_model_type=AIModel.MODEL_TYPE_EMBEDDING, ai_model_class='OPENAI', ai_model_name='other', dimensions=8, enabled=True,
        )
        result = self.import_all(data)

        self.assertEqual(result.stores_to_rebuild, [store_id])
        self.assertEqual(self.vector_query('SELECT to_regclass(%s)', (f'public.{vector_table_name(store_id)}',))[0][0], None)
        self.assertEqual(sorted(q[1] for q in self.queued), ['FILE', 'URL'])
        documents = KnowledgeDocument.objects.filter(knowledge_store__identifier=store_id)
        self.assertEqual(set(documents.values_list('status', flat=True)), {'PENDING'})
        for _, source_type, job_id in self.queued:
            document = documents.get(source_type=source_type)
            self.assertEqual(document.job_id, job_id)
            self.assertIsNone(document.indexer_options)
        self.assertEqual(result.counts['documents_queued'], 2)

    def test_dimension_mismatch_falls_back_to_rebuild(self):
        self.vector_rows[1] = VectorRow('n2', '次元が違う', self._metadata(str(self.pdf.identifier), 1), [1.0, 2.0])
        data = self.zip_bytes()
        store_id = str(self.store.identifier)
        self.remove_source_data()
        result = self.import_all(data)

        self.assertEqual(result.stores_to_rebuild, [store_id])
        self.assertTrue(any('ベクトルを取り込めなかった' in a for a in result.actions))
        self.assertEqual(self.vector_query('SELECT to_regclass(%s)', (f'public.{vector_table_name(store_id)}',))[0][0], None)
        self.assertEqual(len(self.queued), 2)

    def test_missing_file_is_reported(self):
        self.s3.objects.clear()  # エクスポート元にファイルがない
        data = self.zip_bytes()
        store_id = str(self.store.identifier)
        self.remove_source_data()
        result = self.import_all(data)

        # ベクトルは入るので、検索には使える。作り直しはできないので知らせる
        self.assertEqual(len(self.vectors(store_id)), 2)
        self.assertTrue(any('元のファイルがない文書' in a for a in result.actions))
        self.assertEqual(KnowledgeDocument.objects.get(identifier=self.pdf.identifier).status, 'SUCCESS')

    def test_missing_file_in_rebuilt_store_becomes_error(self):
        self.s3.objects.clear()
        data = self.zip_bytes(include_vectors=False)
        self.remove_source_data()
        self.import_all(data)

        pdf = KnowledgeDocument.objects.get(identifier=self.pdf.identifier)
        self.assertEqual(pdf.status, 'ERROR')
        self.assertIn('ファイルを登録し直して', pdf.indexer_last_error)
        self.assertEqual([q[1] for q in self.queued], ['URL'])

    def test_unfinished_documents_are_queued_again(self):
        KnowledgeDocument.objects.filter(pk=self.url.pk).update(status='PROCESSING', indexer_options={'node_count': 2})
        KnowledgeDocument.objects.create(
            group=self.group, knowledge_store=self.store, identifier=uuid.uuid4(), status='DELETE_PENDING',
            source_type='TEXT', text_source='消す予定',
        )
        data = self.zip_bytes()
        self.remove_source_data()
        result = self.import_all(data)

        self.assertEqual(sorted((q[1] or '') for q in self.queued), ['', 'URL'])
        url = KnowledgeDocument.objects.get(identifier=self.url.identifier)
        self.assertEqual(url.status, 'PENDING')
        # ベクトルは入っているので、前の学習の記録（消すときに使う）は残す
        self.assertEqual(url.indexer_options, {'node_count': 2})
        self.assertEqual(KnowledgeDocument.objects.get(text_source='消す予定').status, 'DELETE_PENDING')
        self.assertEqual(result.counts['documents_queued'], 2)

    def test_english_store_uses_plain_full_text_search(self):
        KnowledgeStore.objects.filter(pk=self.store.pk).update(text_search_config='english')
        data = self.zip_bytes()
        store_id = str(self.store.identifier)
        self.remove_source_data()
        self.import_all(data)
        expression = self.vector_query(
            "SELECT pg_get_expr(d.adbin, d.adrelid) FROM pg_attrdef d JOIN pg_attribute a "
            "ON a.attrelid = d.adrelid AND a.attnum = d.adnum WHERE d.adrelid = to_regclass(%s) AND a.attname = 'text_search_tsv'",
            (f'public.{vector_table_name(store_id)}',),
        )[0][0]
        self.assertIn("'english'", expression)
        self.assertNotIn('gen2go_ja_bigram', expression)

    def test_leftover_table_is_replaced(self):
        data = self.zip_bytes()
        store_id = str(self.store.identifier)
        self.remove_source_data()
        self.vector_query(f'CREATE TABLE public."{vector_table_name(store_id)}" (id int); COMMIT')
        self.import_all(data)
        self.assertEqual(len(self.vectors(store_id)), 2)

    def test_queue_failure_is_reported(self):
        data = self.zip_bytes(include_vectors=False)
        self.remove_source_data()
        result = self.run_import(data)
        with ExportReader(io.BytesIO(data)) as reader, \
                mock.patch('console.utils.add_queue', side_effect=RuntimeError('down')):
            KnowledgeImporter(reader, result, s3=self.s3, bucket='bucket').run()
        self.assertTrue(any('キューに入れられませんでした' in a for a in result.actions))
        self.assertEqual(result.counts['documents_queued'], 0)
