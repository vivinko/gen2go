from django.shortcuts import render, redirect
from django.http import HttpResponse, Http404
from django.urls import reverse
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from guardian.core import ObjectPermissionChecker as checker
from guardian.shortcuts import get_objects_for_group, assign_perm
from chardet.universaldetector import UniversalDetector
import uuid
from urllib.parse import urlparse, urlunparse
from botocore.exceptions import ClientError
import tempfile
import csv
import io
import json
import os
from accounts.utils import *
from ..models import *
from ..forms import *
from core.storage_config import get_indexer_s3_bucket_name, get_s3_client
from ..consts import *
from ..utils import *

def ensure_document_change_perm(user, doc):
    # ストアとドキュメントで別のACLになっているので、ストアのACLをドキュメントにコピーする
    if doc is None or doc.knowledge_store is None:
        return False

    permission_checker = checker(user)
    if permission_checker.has_perm('console.change_knowledgedocument', doc):
        return True

    knowledge_store = doc.knowledge_store
    if not permission_checker.has_perm('console.change_knowledgestore', knowledge_store):
        return False

    assign_perm('console.view_knowledgedocument', knowledge_store.group, doc)
    assign_perm('console.change_knowledgedocument', knowledge_store.group, doc)
    assign_perm('console.delete_knowledgedocument', knowledge_store.group, doc)
    return True

def index(request):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    object_list = get_objects_for_group(get_current_group(request), 'console.view_knowledgestore').order_by('id')
    return render(request, 'console/knowledge_store_index.html', {
        'object_list': object_list,
    })

def create(request):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    if request.method == 'POST':
        form = KnowledgeStoreForm(request.POST, initial={
            'group': get_current_group(request),
        })
        if form.is_valid():
            knowledge_store = form.save(commit=False)
            knowledge_store.group = get_current_group(request)
            knowledge_store.status = 'ENABLED'
            knowledge_store.api_key = generate_api_key()
            knowledge_store.save()
            assign_perm('console.view_knowledgestore', get_current_group(request), knowledge_store)
            assign_perm('console.change_knowledgestore', get_current_group(request), knowledge_store)
            assign_perm('console.delete_knowledgestore', get_current_group(request), knowledge_store)
            messages.success(request, 'ナレッジストアを作成しました。')
            return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': knowledge_store.identifier}))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = KnowledgeStoreForm(None, initial={
            'group': get_current_group(request),
            'identifier': uuid.uuid4(),
            'status': 'NEW',
        })
    return render(request, 'console/knowledge_store_edit.html', {
        'form': form,
        'mode': 'create',
    })

def update(request, store_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    knowledge_store = KnowledgeStore.objects.filter(identifier=store_identifier).first()
    docs = KnowledgeDocument.objects.filter(knowledge_store=knowledge_store).only('id', 'status', 'source_type', 'source', 'text_source').order_by('id')
    for i in range(len(docs)):            
        job_name_default = f"{docs[i].source_type.lower()}_{str(knowledge_store.identifier).replace('-', '')[:8]}_{str(docs[i].identifier).replace('-', '')[:8]}"
        existing_job = BatchJob.objects.filter(job_name=job_name_default).first()
        docs[i].existing_job = existing_job

    if not checker(request.user).has_perm('console.change_knowledgestore', knowledge_store):
        raise PermissionDenied
    if request.method == 'POST':
        form = KnowledgeStoreForm(request.POST, instance=knowledge_store)
        if form.is_valid():
            form.save()
            messages.success(request, 'ナレッジストアの設定を変更しました。')
    else:
        form = KnowledgeStoreForm(instance=knowledge_store)
    return render(request, 'console/knowledge_store_edit.html', {
        'form': form,
        'knowledge_store': knowledge_store,
        'docs': docs,
        'mode': 'update',
    })

def delete(request, store_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    store = KnowledgeStore.objects.filter(identifier=store_identifier).first()
    if not checker(request.user).has_perm('console.change_knowledgestore', store):
        raise PermissionDenied
    use_promt_count = Prompt.objects.filter(knowledge_store=store).count()
    if use_promt_count > 0:
        messages.error(request, 'ナレッジストアを使用しているプロンプトがあるため、削除できません。')
        return redirect(reverse('knowledge_store_index'))
    store.status = 'DELETE_PENDING'
    store.save()
    job_id = uuid.uuid4()
    docs = KnowledgeDocument.objects.filter(knowledge_store=store).all()
    if len(docs):
        for doc in docs:
            doc.job_id = job_id
            doc.status = 'DELETE_PENDING'
            doc.save()
        if add_queue(doc.knowledge_store.identifier, None, job_id):
            messages.success(request, '削除ジョブを実行しました。')
        else:
            messages.error(request, '削除ジョブの追加に失敗しました。')
    else:
        store.status = 'DELETED'
        store.deleted = True
        store.save()
    return redirect(reverse('knowledge_store_index'))

def add_text(request, store_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    knowledge_store = KnowledgeStore.objects.filter(identifier=store_identifier).first()
    if not checker(request.user).has_perm('console.change_knowledgestore', knowledge_store):
        raise PermissionDenied
    if request.method == 'POST':
        form = KnowledgeDocumentForm(request.POST)
        if form.is_valid():
            doc = form.save(commit=False)
            doc.identifier = uuid.uuid4()
            doc.group = knowledge_store.group
            doc.knowledge_store = knowledge_store
            doc.status = 'PENDING'
            job_id = uuid.uuid4()
            doc.job_id = job_id
            doc.save()
            assign_perm('console.view_knowledgedocument', knowledge_store.group, doc)
            assign_perm('console.change_knowledgedocument', knowledge_store.group, doc)
            assign_perm('console.delete_knowledgedocument', knowledge_store.group, doc)
            if add_queue(knowledge_store.identifier, 'TEXT', job_id):
                messages.success(request, '文書を追加しました。学習の完了までお待ちください。')
            else:
                messages.error(request, '学習ジョブの追加に失敗しました。')
            return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
        else:
            print(form.errors)
            messages.error(request, '入力エラーがあります。')
    else:
        form = KnowledgeDocumentForm(initial={
            'source_type': 'TEXT',
            'status': 'NEW',
        })
    return render(request, 'console/knowledge_document_edit.html', {
        'form': form,
        'knowledge_store': knowledge_store,
        'source_type': 'TEXT',
        'mode': 'create',
    })

def add_url(request, store_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    knowledge_store = KnowledgeStore.objects.filter(identifier=store_identifier).first()
    if not checker(request.user).has_perm('console.change_knowledgestore', knowledge_store):
        raise PermissionDenied
    if request.method == 'POST':
        form = KnowledgeDocumentUrlForm(request.POST)
        if form.is_valid():
            job_id = uuid.uuid4()
            success_count = 0
            error_count = 0
            for url in form.cleaned_data['urls'].split('\n'):
                try:
                    parsed_url = urlparse(url)
                    if parsed_url.scheme != '' and parsed_url.netloc != '':
                        doc = KnowledgeDocument(
                            identifier = uuid.uuid4(),
                            group=knowledge_store.group,
                            knowledge_store=knowledge_store,
                            status='PENDING',
                            source_type='URL',
                            source=urlunparse(parsed_url),
                            job_id=job_id,
                        )
                        doc.save()
                        assign_perm('console.view_knowledgedocument', knowledge_store.group, doc)
                        assign_perm('console.change_knowledgedocument', knowledge_store.group, doc)
                        assign_perm('console.delete_knowledgedocument', knowledge_store.group, doc)
                        success_count += 1
                    else:
                        error_count += 1
                except Exception as e:
                    error_count += 1
                    continue
            if success_count > 0:
                if add_queue(knowledge_store.identifier, 'URL', job_id):
                    if error_count < 1:
                        messages.success(request, f'URLを{success_count}件、追加しました。学習の完了までお待ちください。')
                    else:
                        messages.warning(request, f'URLを{success_count}件、追加しました。{error_count}件は異常なURLなため追加しませんでした。学習の完了までお待ちください。')
                    return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
                else:
                    messages.error(request, 'ジョブの追加に失敗しました。')
            else:
                messages.error(request, 'すべてのURLを追加できませんでした。URLを確認して、再度追加してみてください。')
        else:
            print(form.errors)
            messages.error(request, '入力エラーがあります。')
    else:
        form = KnowledgeDocumentUrlForm(initial={
            'source_type': 'URL'
        })
    return render(request, 'console/knowledge_document_edit.html', {
        'form': form,
        'knowledge_store': knowledge_store,
        'source_type': 'URL',
        'mode': 'create',
    })

def add_sitemap(request, store_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    knowledge_store = KnowledgeStore.objects.filter(identifier=store_identifier).first()
    if not checker(request.user).has_perm('console.change_knowledgestore', knowledge_store):
        raise PermissionDenied
    if request.method == 'POST':
        form = KnowledgeDocumentForm(request.POST)
        if form.is_valid():
            doc = form.save(commit=False)
            doc.identifier = uuid.uuid4()
            doc.group = knowledge_store.group
            doc.knowledge_store = knowledge_store
            doc.status = 'PENDING'
            job_id = uuid.uuid4()
            doc.job_id = job_id
            doc.save()
            assign_perm('console.view_knowledgedocument', knowledge_store.group, doc)
            assign_perm('console.change_knowledgedocument', knowledge_store.group, doc)
            assign_perm('console.delete_knowledgedocument', knowledge_store.group, doc)
            if add_queue(knowledge_store.identifier, 'SITEMAP', job_id):
                messages.success(request, 'サイトマップを追加しました。学習の完了までお待ちください。')
            else:
                messages.error(request, '学習ジョブの追加に失敗しました。')
            return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
        else:
            print(form.errors)
            messages.error(request, '入力エラーがあります。')
    else:
        form = KnowledgeDocumentForm(initial={
            'source_type': 'SITEMAP',
            'status': 'NEW',
        })
    return render(request, 'console/knowledge_document_edit.html', {
        'form': form,
        'knowledge_store': knowledge_store,
        'source_type': 'SITEMAP',
        'mode': 'create',
    })

def add_csv(request, store_identifier):
    return add_file_proc(request, store_identifier, 'CSV')

def add_file(request, store_identifier):
    return add_file_proc(request, store_identifier, 'FILE')

def add_image_doc(request, store_identifier):
    return add_file_proc(request, store_identifier, 'IMAGE_DOC')

def add_file_proc(request, store_identifier, source_type):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    knowledge_store = KnowledgeStore.objects.filter(identifier=store_identifier).first()
    if not checker(request.user).has_perm('console.change_knowledgestore', knowledge_store):
        raise PermissionDenied
    if request.method == 'POST':
        form = KnowledgeDocumentFileForm(request.POST, request.FILES)
        if form.is_valid():
            files = request.FILES.getlist('file')
            job_id = uuid.uuid4()
            s3_bucket_name = get_indexer_s3_bucket_name()
            s3 = get_s3_client()
            success_count = 0
            error_count = 0
            for f in files:
                doc_identifier = uuid.uuid4()
                doc_path = os.path.join(str(knowledge_store.identifier), str(doc_identifier))
                if f.content_type in SUPPORT_FILE_TYPES.keys():
                    try:
                        filename = '%s.%s' % (str(doc_identifier), SUPPORT_FILE_TYPES[f.content_type])
                        s3.upload_fileobj(
                            f,
                            s3_bucket_name,
                            os.path.join(doc_path, filename),
                            ExtraArgs={'ContentType': f.content_type}
                        )
                        doc = KnowledgeDocument(
                            identifier=doc_identifier,
                            group=knowledge_store.group,
                            knowledge_store=knowledge_store,
                            status='PENDING',
                            source_type=source_type,
                            source=filename,
                            text_source=f.name,
                            job_id=job_id,
                        )
                        doc.save()
                        assign_perm('console.view_knowledgedocument', knowledge_store.group, doc)
                        assign_perm('console.change_knowledgedocument', knowledge_store.group, doc)
                        assign_perm('console.delete_knowledgedocument', knowledge_store.group, doc)
                        success_count += 1
                    except Exception as e:
                        error_count += 1
                        continue                        
                else:
                    error_count += 1
                    continue
            if success_count > 0:
                if add_queue(knowledge_store.identifier, source_type, job_id):
                    if error_count < 1:
                        messages.success(request, f'ファイルを{success_count}件、追加しました。学習の完了までお待ちください。')
                    else:
                        messages.warning(request, f'ファイルを{success_count}件、追加しました。{error_count}件は異常なファイルなため追加しませんでした。学習の完了までお待ちください。')
                    return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
                else:
                    messages.error(request, 'ジョブの追加に失敗しました。')
            else:
                messages.error(request, 'すべてのファイルを追加できませんでした。ファイルを確認して、再度追加してみてください。')
        else:
            print(form.errors)
            messages.error(request, '入力エラーがあります。')
    else:
        form = KnowledgeDocumentFileForm(initial={
            'source_type': source_type,
            'status': 'NEW',
        })
    return render(request, 'console/knowledge_document_edit.html', {
        'form': form,
        'knowledge_store': knowledge_store,
        'source_type': source_type,
        'mode': 'create',
    })

def update_document(request, store_identifier, doc_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
    if doc.knowledge_store.identifier != store_identifier:
        raise PermissionDenied
    if not ensure_document_change_perm(request.user, doc):
        raise PermissionDenied
    
    form = KnowledgeDocumentForm(instance=doc)
    store_results = None
    if doc.text_source is not None and doc.text_source != '':
        csv_data = io.StringIO(doc.text_source)
        reader = csv.reader(csv_data)
        store_results = list(reader)    
    
    if request.method == 'POST':
        if doc.source_type in ['CSV', 'FILE', 'IMAGE_DOC']:
            form = KnowledgeDocumentForm(request.POST, request.FILES, instance=doc)
        else:
            form = KnowledgeDocumentForm(request.POST, instance=doc)
        if form.is_valid():
            successed = True
            doc = form.save(commit=False)
            doc.status = 'PENDING'
            job_id = uuid.uuid4()
            doc.job_id = job_id
            if doc.source_type in ['CSV', 'FILE', 'IMAGE_DOC']:
                files = request.FILES.getlist('file')
                f = files[0]
                s3_bucket_name = get_indexer_s3_bucket_name()
                doc_path = os.path.join(str(doc.knowledge_store.identifier), str(doc_identifier))
                s3 = get_s3_client()
                if f.content_type in SUPPORT_FILE_TYPES.keys():
                    try:
                        filename = '%s.%s' % (str(doc_identifier), SUPPORT_FILE_TYPES[f.content_type])
                        s3.upload_fileobj(
                            f,
                            s3_bucket_name,
                            os.path.join(doc_path, filename),
                            ExtraArgs={'ContentType': f.content_type}
                        )
                        doc.source=filename
                        doc.text_source=f.name
                    except Exception as e:
                        messages.error(request, 'ファイルのアップロードに失敗しました。再度、やり直してください。')
                        successed = False
                else:
                    messages.error(request, 'アップロードされたファイルには対応していません。')
                    successed = False

            if successed:
                doc.save()
                if add_queue(doc.knowledge_store.identifier, doc.source_type, doc.job_id):
                    if doc.source_type == 'TEXT':
                        messages.success(request, '文書を変更しました。学習の完了までお待ちください。')
                    elif doc.source_type == 'URL':
                        messages.success(request, 'URLを変更しました。学習の完了までお待ちください。')
                    elif doc.source_type == 'SITEMAP':
                        messages.success(request, 'サイトマップURLを変更しました。学習の完了までお待ちください。')
                    elif doc.source_type == 'CSV':
                        messages.success(request, 'CSVファイルを変更しました。学習の完了までお待ちください。')
                    elif doc.source_type == 'FILE':
                        messages.success(request, 'ファイルを変更しました。学習の完了までお待ちください。')
                    elif doc.source_type == 'IMAGE_DOC':
                        messages.success(request, 'ファイルを変更しました。学習の完了までお待ちください。')
                    return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
                else:
                    messages.error(request, '学習ジョブの追加に失敗しました。')
        else:
            messages.error(request, 'エラーがあります。')
            doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()

    return render(request, 'console/knowledge_document_edit.html', {
        'form': form,
        'doc': doc,
        'knowledge_store': doc.knowledge_store,
        'source_type': doc.source_type,
        'mode': 'update',
        'store_results': store_results,
    })

def download_document(request, store_identifier, doc_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
    if not ensure_document_change_perm(request.user, doc):
        raise PermissionDenied
    if doc.knowledge_store.identifier != store_identifier:
        raise PermissionDenied

    s3_bucket_name = get_indexer_s3_bucket_name()
    s3 = get_s3_client()
    object_path = os.path.join(str(store_identifier), str(doc_identifier), doc.source)
    with tempfile.TemporaryDirectory() as temp_dir:
        file_path = os.path.join(temp_dir, doc.source)
        try:
            s3.download_file(s3_bucket_name, object_path, file_path)
        except ClientError:
            raise FileNotFoundError
        with open(file_path, 'rb') as f:
            response = HttpResponse(f.read(), content_type='application/octet-stream')
            response['Content-Disposition'] = f'attachment; filename={doc.source}'
        return response

def delete_document(request, store_identifier, doc_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
    if not ensure_document_change_perm(request.user, doc):
        raise PermissionDenied
    if doc.knowledge_store.identifier != store_identifier:
        raise PermissionDenied
    job_id = uuid.uuid4()
    doc.job_id = job_id
    doc.status = 'DELETE_PENDING'
    doc.save()
    if add_queue(doc.knowledge_store.identifier, doc.source_type, job_id):
        messages.success(request, '削除ジョブを実行しました。')
        return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
    else:
        messages.error(request, '削除ジョブの追加に失敗しました。')

def batch_job(request, store_identifier, doc_identifier):
    """
    knowledge_doc と同じ権限・実験モードで batch_jobs を登録/更新する。
    ユーザー入力は cron と有効/無効のみ。その他はシステムが固定値を設定。
    """
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
    if not ensure_document_change_perm(request.user, doc):
        raise PermissionDenied
    if doc.knowledge_store.identifier != store_identifier:
        raise PermissionDenied
    if doc.source_type != 'SITEMAP' and doc.source_type != 'URL':
        raise Http404

    experimental_mode = Config.objects.filter(group=doc.group, config_key='experimental_mode').first()
    if not (experimental_mode and experimental_mode.config_value == '1'):
        messages.error(request, '実験モードが有効な場合のみ利用できます。')
        return redirect(reverse('knowledge_document_update', kwargs={'store_identifier': store_identifier, 'doc_identifier': doc_identifier}))

    job_name_default = f"{doc.source_type.lower()}_{str(doc.knowledge_store.identifier).replace('-', '')[:8]}_{str(doc.identifier).replace('-', '')[:8]}"
    base_payload = {
        'knowledge_store_identifier': str(doc.knowledge_store.identifier),
        'source_type': doc.source_type,
        'job_id': str(doc.job_id)
    }
    # core/batch-dispatcherのknowledge_reindexハンドラが、このペイロードをそのまま
    # indexer_jobsに投入する。
    payload = base_payload
    existing_job = BatchJob.objects.filter(job_name=job_name_default).first()

    # プランに応じて利用可能な頻度を制限
    plan = GroupProfile.objects.get(pk=doc.group.pk).effective_charge_plan
    allowed_frequencies = BATCH_JOB_ALLOWED_FREQUENCIES.get(plan, ['weekly'])

    def cron_to_initial(expr):
        """
        システムが生成した形式のみを対象に初期値を推定する。
        """
        try:
            parts = expr.split()
            if len(parts) < 5:
                return {}
            minute, hour, dom, _, dow = parts
            if dom != '*' and dow == '*':
                return {'frequency': 'monthly', 'time_hour': hour, 'time_minute': minute, 'month_day': dom}
            if dow != '*' and dom == '*':
                return {'frequency': 'weekly', 'time_hour': hour, 'time_minute': minute, 'weekday': dow}
            if dom == '*' and dow == '*':
                return {'frequency': 'daily', 'time_hour': hour, 'time_minute': minute}
        except Exception:
            return {}
        return {}

    if request.method == 'POST':
        form = BatchJobForm(request.POST, allowed_frequencies=allowed_frequencies)
        if form.is_valid():
            job = existing_job or BatchJob()
            job.job_name = job_name_default
            job.handler_name = BatchJob.HANDLER_KNOWLEDGE_REINDEX
            job.tz = 'Asia/Tokyo'
            job.payload = payload
            job.timeout_sec = 600
            job.max_retry = 1
            job.concurrency_key = job_name_default
            job.cron = form.cleaned_data['cron']
            job.enabled = form.cleaned_data.get('enabled', True)
            job.save()
            messages.success(request, '自動実行を設定しました。')
            return redirect(reverse('knowledge_document_batch_job', kwargs={'store_identifier': store_identifier, 'doc_identifier': doc_identifier}))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        initial = {}
        if existing_job:
            initial.update(cron_to_initial(existing_job.cron or ''))
            initial['enabled'] = existing_job.enabled
        if initial.get('frequency') not in allowed_frequencies and allowed_frequencies:
            initial['frequency'] = allowed_frequencies[0]
        form = BatchJobForm(initial=initial, allowed_frequencies=allowed_frequencies)

    # 実行ログ（最新20件）
    runs = BatchJobRun.objects.filter(job_name=job_name_default).order_by('-invoked_at')[:20]

    freq_label_map = {'daily': '毎日', 'weekly': '毎週', 'monthly': '毎月'}
    allowed_frequency_labels = [freq_label_map[f] for f in allowed_frequencies if f in freq_label_map]

    return render(request, 'console/knowledge_batch_job.html', {
        'form': form,
        'doc': doc,
        'knowledge_store': doc.knowledge_store,
        'job_name_default': job_name_default,
        'runs': runs,
        'base_payload': json.dumps(base_payload, indent=2),
        'allowed_frequencies': allowed_frequency_labels,
    })

def rerun_job(request, store_identifier, doc_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
    if not ensure_document_change_perm(request.user, doc):
        raise PermissionDenied
    if doc.knowledge_store.identifier != store_identifier:
        raise PermissionDenied
    same_job_docs = KnowledgeDocument.objects.filter(job_id=doc.job_id).all()
    for same_job_doc in same_job_docs:
        same_job_doc.status = 'PENDING'
        same_job_doc.save()
    if add_queue(doc.knowledge_store.identifier, doc.source_type, doc.job_id):
        messages.success(request, '学習ジョブを再実行しました。')
        return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
    else:
        messages.error(request, '学習ジョブの追加に失敗しました。')

def view(request, store_identifier, doc_identifier):
    doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
    if not ensure_document_change_perm(request.user, doc):
        raise PermissionDenied
    if doc.knowledge_store.identifier != store_identifier:
        raise PermissionDenied
    
    content = None
    if doc.source_type == 'TEXT':
        content = doc.text_source
    elif doc.source_type == 'CSV':
        # S3から転送
        s3_bucket_name = get_indexer_s3_bucket_name()
        s3 = get_s3_client()
        object_path = os.path.join(str(store_identifier), str(doc_identifier), doc.source)
        with tempfile.TemporaryDirectory() as temp_dir:
            file_path = os.path.join(temp_dir, doc.source)
            # 旧パス対応
            try:
                s3.download_file(s3_bucket_name, object_path, file_path)
            except ClientError:
                try:
                    object_path = os.path.join(str(store_identifier), str(doc.job_id), doc.source)
                    s3.download_file(s3_bucket_name, object_path, file_path)
                except Exception as e:
                    raise FileNotFoundError
            char_code = None
            with open(file_path, 'rb') as f:
                detector = UniversalDetector()
                for line in f:
                    detector.feed(line)
                    if detector. done:
                        break
                detector.close()
                char_code = detector.result
            with open(file_path, 'r', encoding=char_code['encoding']) as f:
                content = f.read()
            content = list(csv.reader(io.StringIO(content)))

    return render(request, 'console/knowledge_document_view.html', {
        'doc': doc,
        'content': content,
        'knowledge_store': doc.knowledge_store,
        'source_type': doc.source_type,
    })

def download(request, store_identifier, doc_identifier, file_name):
    doc = KnowledgeDocument.objects.filter(identifier=doc_identifier).first()
    if not ensure_document_change_perm(request.user, doc):
        raise PermissionDenied
    if doc.knowledge_store.identifier != store_identifier:
        raise PermissionDenied
    # S3から転送
    s3_bucket_name = get_indexer_s3_bucket_name()
    s3 = get_s3_client()
    object_path = os.path.join(str(store_identifier), str(doc_identifier), file_name)
    with tempfile.TemporaryDirectory() as temp_dir:
        file_path = os.path.join(temp_dir, file_name)
        # 旧パス対応
        try:
            s3.download_file(s3_bucket_name, object_path, file_path)
        except ClientError:
            try:
                object_path = os.path.join(str(store_identifier), str(doc.job_id), file_name)
                s3.download_file(s3_bucket_name, object_path, file_path)
            except Exception as e:
                raise FileNotFoundError
        # ブラウザに送信
        (basename, ext) = os.path.splitext(file_name)
        ext = ext.lower()
        content_type = ''
        if ext == '.pdf':
            content_type = 'application/pdf'
        elif ext == '.docx':
            content_type = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
        elif ext == '.pptx':
            content_type = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
        with open(file_path, 'rb') as f:
            response = HttpResponse(f.read(), content_type=content_type)
            response['Content-Disposition'] = 'inline; filename=%s' % file_name
        return response

def regenerate_api_key(request, store_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    knowledge_store = KnowledgeStore.objects.filter(identifier=store_identifier).first()
    if not checker(request.user).has_perm('console.change_knowledgestore', knowledge_store):
        raise PermissionDenied
    if request.method == 'POST':
        knowledge_store.api_key = generate_api_key()
        knowledge_store.save()
        messages.success(request, 'APIキーを再発行しました。')
        return redirect(reverse('knowledge_store_update', kwargs={'store_identifier': store_identifier}))
    raise Http404("Requested page not found")
