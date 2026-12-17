from django.conf import settings
from django.shortcuts import render, redirect
from django.http import Http404
from django.urls import reverse
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.db import transaction
from guardian.core import ObjectPermissionChecker as checker
from guardian.shortcuts import get_objects_for_group, assign_perm
from django.forms import inlineformset_factory
from django.utils import timezone
import datetime
import json
import logging
import uuid
import pytz
from accounts.utils import *
from ..models import *
from ..forms import *
from ..consts import *
from ..utils import *

logger = logging.getLogger('gen2go')

def _kick_chat_analytics_batch(prompt):
    default_start = datetime.date(2024, 5, 1)
    latest = ChatAnalyticsDaily.objects.filter(
        group=prompt.group,
        prompt_identifier=prompt.identifier,
    ).order_by('-date').first()
    if latest and latest.date:
        start_date = latest.date + datetime.timedelta(days=1)
    else:
        start_date = default_start

    jst = pytz.timezone('Asia/Tokyo')
    now_jst = timezone.localtime(timezone.now(), jst)
    end_date = now_jst.date() - datetime.timedelta(days=1)

    if end_date < start_date:
        logger.info(
            'Skip chat analytics batch: prompt=%s start_date=%s end_date=%s',
            prompt.identifier,
            start_date,
            end_date,
        )
        return False

    # core/batch-dispatcherに即時実行させる一回限りのジョブとして登録する。
    # enabled=Falseなのでcronでは実行されず、run_requested_atによって次のポーリング
    # （既定60秒間隔）で1回だけ実行される。
    job_name = f'BATCH_CHAT_LOG_ANALYTICS_MANUAL_{prompt.identifier.hex}'
    payload = {
        'prompt_identifiers': [str(prompt.identifier)],
        'start_date': start_date.strftime('%Y-%m-%d'),
        'end_date': end_date.strftime('%Y-%m-%d'),
    }
    try:
        BatchJob.objects.update_or_create(
            job_name=job_name,
            defaults=dict(
                handler_name=BatchJob.HANDLER_CHAT_LOG_ANALYTICS,
                # enabled=Falseの行ではcronは使われないが、列が必須のため形式上の値を入れる。
                cron='0 0 1 1 *',
                tz='Asia/Tokyo',
                enabled=False,
                payload=payload,
                max_retry=0,
                concurrency_key=job_name,
                run_requested_at=timezone.now(),
            ),
        )
        return True
    except Exception as exc:
        logger.warning(
            'Failed to request chat analytics batch: prompt=%s reason=%s',
            prompt.identifier,
            exc,
        )
        return False

def index(request):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    object_list = get_objects_for_group(get_current_group(request), 'console.view_prompt').order_by('id')
    return render(request, 'console/prompt_index.html', {
        'object_list': object_list,
    })

def create(request):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    if request.method == 'POST':
        form = PromptForm(request.POST, group=get_current_group(request))
        if form.is_valid():
            prompt = form.save(commit=False)
            prompt.group = get_current_group(request)
            prompt.api_key = generate_api_key()
            prompt.save()
            assign_perm('console.view_prompt', get_current_group(request), prompt)
            assign_perm('console.change_prompt', get_current_group(request), prompt)
            assign_perm('console.delete_prompt', get_current_group(request), prompt)
            messages.success(request, 'プロンプトを保存しました。')
            return redirect(reverse('prompt_update', kwargs={'identifier': prompt.identifier}))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = PromptForm(None, group=get_current_group(request), initial={
            'group': get_current_group(request),
            'identifier': uuid.uuid4(),
        })
    return render(request, 'console/prompt_edit.html', {
        'form': form
    })

def template_index(request):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    object_list = Prompt.objects.filter(is_template=True).all()
    return render(request, 'console/prompt_template.html', {
        'object_list': object_list,
    })

def template_copy(request, identifier):
    prompt = Prompt.objects.filter(is_template=True, identifier=identifier).first()
    if not prompt:
        raise FileNotFoundError
    _copy_prompt(request, prompt, prefix=False, from_template=True)
    messages.success(request, 'プロンプトを作成しました。')
    return redirect(reverse('prompt_index'))

def update(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    if request.method == 'POST':
        form = PromptForm(request.POST, instance=prompt, group=prompt.group)
        if form.is_valid():
            prompt = form.save()
            messages.success(request, 'プロンプトを保存しました。')
            return redirect(reverse('prompt_update', kwargs={'identifier': prompt.identifier}))
    else:
        form = PromptForm(instance=prompt, group=prompt.group)
    return render(request, 'console/prompt_edit.html', {
        'form': form,
        'prompt': prompt,
    })

def design(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    if not (prompt.use_ai_app or prompt.use_chat):
        messages.warning(request, 'デザイン設定はAIアプリまたはナレッジチャットが有効な場合のみ利用できます。')
        return redirect(reverse('prompt_update', kwargs={'identifier': prompt.identifier}))
    if request.method == 'POST':
        form = PromptDesignForm(request.POST, instance=prompt)
        if form.is_valid():
            form.save()
            messages.success(request, 'デザイン設定を保存しました。')
            return redirect(reverse('prompt_design', kwargs={'identifier': prompt.identifier}))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = PromptDesignForm(instance=prompt)
    return render(request, 'console/prompt_design.html', {
        'form': form,
        'prompt': prompt,
    })

def copy(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    _copy_prompt(request, prompt)
    messages.success(request, 'プロンプトを複製しました。')
    return redirect(reverse('prompt_index'))

def _copy_prompt(request, prompt, prefix=True, from_template=False):
    old_id = prompt.pk
    prompt.pk = None
    if prefix:
        prompt.name += '（コピー）'
    prompt.identifier = uuid.uuid4()
    prompt.api_key = generate_api_key()
    prompt.group = get_current_group(request)
    if from_template:
        # テンプレートは別のグループのプロンプトなので、そのグループのナレッジストアや許可オリジンは引き継がない
        prompt.knowledge_store = None
        prompt.allow_origins = ''
    prompt.is_template = False
    prompt.save()
    assign_perm('console.view_prompt', get_current_group(request), prompt)
    assign_perm('console.change_prompt', get_current_group(request), prompt)
    assign_perm('console.delete_prompt', get_current_group(request), prompt)
    prompt_examples = PromptExample.objects.filter(prompt_id=old_id).all()
    for prompt_example in prompt_examples:
        prompt_example.pk = None
        prompt_example.identifier = uuid.uuid4()
        prompt_example.prompt = prompt
        prompt_example.save()
    tools = Tool.objects.filter(prompt_id=old_id).all()
    for tool in tools:
        old_tool_id = tool.pk
        tool.pk = None
        tool.prompt = prompt
        if tool.invoke_prompt_id is not None and tool.invoke_prompt.group_id != prompt.group_id:
            tool.invoke_prompt = None
        tool.save()
        tool_params = ToolParam.objects.filter(tool_id=old_tool_id).all()
        for tool_param in tool_params:
            tool_param.pk = None
            tool_param.tool = tool
            tool_param.save()
    output_params = OutputParam.objects.filter(prompt_id=old_id).all()
    for output_param in output_params:
        output_param.pk = None
        output_param.prompt = prompt
        output_param.save()

def delete(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    prompt.delete()
    messages.success(request, 'プロンプトを削除しました。')
    return redirect(reverse('prompt_index'))

def knowledge_store(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    if request.method == 'POST':
        form = PromptKnowledgeStoreForm(request.POST, instance=prompt, group=prompt.group)
        if form.is_valid():
            prompt = form.save()
            messages.success(request, 'ナレッジストア使用設定を保存しました。')
            return redirect(reverse('prompt_knowledge_store', kwargs={'identifier': prompt.identifier}))
    else:
        form = PromptKnowledgeStoreForm(instance=prompt, group=prompt.group)            
    return render(request, 'console/prompt_knowledge_store.html', {
        'form': form,
        'prompt': prompt,
    })

def prompt_examples(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    if request.method == 'POST':
        form = PromptUseExamplesForm(request.POST, instance=prompt)
        if form.is_valid():
            prompt = form.save()
            messages.success(request, 'プロンプト使用設定を保存しました。')
            return redirect(reverse('prompt_examples', kwargs={'identifier': prompt.identifier}))
    else:
        form = PromptUseExamplesForm(instance=prompt)            
    prompt_examples = PromptExample.objects.filter(prompt=prompt).order_by('id').all()
    return render(request, 'console/prompt_examples.html', {
        'form': form,
        'prompt': prompt,
        'object_list': prompt_examples,
    })

def create_prompt_example(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    prompt_examples_count = PromptExample.objects.filter(prompt=prompt).count()
    if request.method == 'POST':
        form = PromptExampleForm(request.POST)
        if form.is_valid():
            prompt_example = form.save(commit=False)
            prompt_example.identifier = uuid.uuid4()
            prompt_example.prompt = prompt
            prompt_example.save()
            messages.success(request, 'サンプル文例を追加しました。')
            return redirect(reverse('prompt_examples', kwargs={'identifier': prompt.identifier}))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = PromptExampleForm(None, initial={
            'prompt': prompt,
            'enabled': True,
        })
    return render(request, 'console/prompt_example_edit.html', {
        'prompt': prompt,
        'form': form,
    })

def update_prompt_example(request, identifier, example_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    prompt_example = PromptExample.objects.filter(prompt=prompt, identifier=example_identifier).first()
    if not prompt_example:
        raise FileNotFoundError
    if request.method == 'POST':
        form = PromptExampleForm(request.POST, instance=prompt_example)
        if form.is_valid():
            form.save()
            messages.success(request, 'サンプル文例を保存しました。')
            return redirect(reverse('prompt_examples', kwargs={'identifier': prompt.identifier}))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = PromptExampleForm(instance=prompt_example)
    return render(request, 'console/prompt_example_edit.html', {
        'prompt': prompt,
        'form': form,
    })

def delete_prompt_example(request, identifier, example_identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    prompt_example = PromptExample.objects.filter(prompt=prompt, identifier=example_identifier).first()
    if not prompt_example:
        raise FileNotFoundError
    prompt_example.delete()
    messages.success(request, 'サンプル文例を削除しました。')
    return redirect(reverse('prompt_examples', kwargs={'identifier': prompt.identifier}))

def output_parser(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    OutputParamFormset = inlineformset_factory(Prompt, OutputParam, form=PromptOutputParamForm, extra=10, can_delete=True, can_order=False)
    formset = None
    if request.method == 'POST':
        form = PromptOutputParserForm(request.POST, instance=prompt)
        formset = OutputParamFormset(request.POST, instance=prompt)
        if form.is_valid():
            try:
                with transaction.atomic():
                    prompt = form.save()
                    if form.cleaned_data.get('json_edit'):
                        if not form.cleaned_data.get('json_content'):
                            raise ValueError('出力パラメータの内容を入力してください。')
                        params_list = json.loads(form.cleaned_data.get('json_content'))
                        OutputParam.objects.filter(prompt=prompt).delete()
                        for param in params_list:
                            output_param = OutputParam()
                            output_param.prompt = prompt
                            output_param.param_key = param['param_key']
                            output_param.required = param.get('required', False)
                            output_param.param_value = param.get('default_value', '')
                            output_param.description = param.get('description', '')
                            output_param.save()
                        messages.success(request, 'プロンプト出力制御を保存しました。')
                    else:
                        if formset.is_valid():
                            formset.save()
                            messages.success(request, 'プロンプト出力制御を保存しました。')
                        else:
                            raise ValueError('入力エラーがあります。')
                return redirect(reverse('prompt_output_parser', kwargs={'identifier': prompt.identifier}))
            except json.JSONDecodeError:
                messages.error(request, 'JSONの形式が正しくありません。')
            except ValueError as e:
                messages.error(request, str(e))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = PromptOutputParserForm(instance=prompt)
        formset = OutputParamFormset(instance=prompt)
    params_list = []
    params = OutputParam.objects.filter(prompt=prompt).order_by('id').all()
    for param in params:
        params_list.append({
            'param_key': param.param_key,
            'required': param.required,
            'default_value': param.param_value,
            'description': param.description,
        })
    form.fields['json_content'].initial = json.dumps(params_list, indent=4, ensure_ascii=False)
    return render(request, 'console/prompt_output_parser.html', {
        'form': form,
        'formset': formset,
        'prompt': prompt,
    })


def tools(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    tools = Tool.objects.filter(prompt=prompt).order_by('id').all()
    if request.method == 'POST':
        form = PromptToolForm(request.POST, instance=prompt)
        if form.is_valid():
            prompt = form.save()
            messages.success(request, 'ツール使用設定を保存しました。')
            return redirect(reverse('prompt_tools', kwargs={'identifier': prompt.identifier}))
        else:
            messages.error(request, '入力エラーがあります。')
    else:
        form = PromptToolForm(instance=prompt)
    return render(request, 'console/prompt_tools.html', {
        'prompt': prompt,
        'object_list': tools,
        'form': form,
    })


def _get_mcp_client_initial(tool):
    params = ToolParam.objects.filter(tool=tool, param_key__in=MCP_CLIENT_PARAM_KEYS)
    initial = {}
    for param in params:
        value = param.param_value
        config = MCP_CLIENT_PARAM_CONFIG_MAP.get(param.param_key, {})
        field_type = config.get('field_type')
        if field_type == 'integer':
            try:
                value = int(value)
            except (TypeError, ValueError):
                pass
        elif param.param_key in MCP_CLIENT_JSON_FIELDS:
            try:
                parsed = json.loads(value)
                value = json.dumps(parsed, indent=4, ensure_ascii=False)
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        initial[param.param_key] = value
    return initial


def _save_mcp_client_params(tool, params):
    ToolParam.objects.filter(tool=tool, param_key__in=MCP_CLIENT_PARAM_KEYS).delete()
    for key in MCP_CLIENT_PARAM_KEYS:
        value = params.get(key)
        if value in [None, '']:
            continue
        if not isinstance(value, str):
            value = str(value)
        ToolParam.objects.create(tool=tool, param_key=key, param_value=value)

def create_tool(request, identifier, tool_type):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    ToolParamFormset = inlineformset_factory(Tool, ToolParam, form=ToolParamForm, extra=10, can_delete=True, can_order=False)
    formset = None
    param_form = None
    if request.method == 'POST':
        form = ToolForm(request.POST)
        if tool_type == 'mcp_client':
            param_form = McpClientToolParamForm(request.POST)
            param_form_is_valid = param_form.is_valid()
        else:
            param_form_is_valid = True
        if form.is_valid() and param_form_is_valid:
            tool = form.save(commit=False)
            tool.prompt = prompt
            tool.save()
            if tool_type in ['api', 'exec_code']:
                formset = ToolParamFormset(request.POST, instance=tool)
                if formset.is_valid():
                    formset.save()
                    messages.success(request, 'ツールを追加しました。')
                    return redirect(reverse('prompt_tools', kwargs={'identifier': prompt.identifier}))
                else:
                    messages.error(request, '入力エラーがあります。')
            elif tool_type == 'mcp_client':
                _save_mcp_client_params(tool, param_form.cleaned_data if param_form else {})
                messages.success(request, 'ツールを追加しました。')
                return redirect(reverse('prompt_tools', kwargs={'identifier': prompt.identifier}))
            else:
                messages.success(request, 'ツールを追加しました。')
                return redirect(reverse('prompt_tools', kwargs={'identifier': prompt.identifier}))
        else:
            if tool_type == 'mcp_client' and param_form is None:
                param_form = McpClientToolParamForm(request.POST)
            messages.error(request, '入力エラーがあります。')
    else:
        form = ToolForm(initial={
            'prompt': prompt,
            'enabled': True,
            'tool_type': tool_type,
        })
        if tool_type in ['api', 'exec_code']:
            formset = ToolParamFormset()
        elif tool_type == 'mcp_client':
            param_form = McpClientToolParamForm()
    return render(request, 'console/prompt_tool_edit.html', {
        'prompt': prompt,
        'form': form,
        'formset': formset,
        'param_form': param_form,
        'tool_type': tool_type,
    })

def update_tool(request, identifier, name):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    tool = Tool.objects.filter(prompt=prompt, name=name).first()
    if not tool:
        raise FileNotFoundError
    ToolParamFormset = inlineformset_factory(Tool, ToolParam, form=ToolParamForm, extra=10, can_delete=True, can_order=False)
    formset = None
    param_form = None
    if request.method == 'POST':
        form = ToolForm(request.POST, instance=tool)
        if tool.tool_type == 'mcp_client':
            param_form = McpClientToolParamForm(request.POST)
            param_form_is_valid = param_form.is_valid()
        else:
            param_form_is_valid = True
        if form.is_valid() and param_form_is_valid:
            form.save()
            if tool.tool_type in ['api', 'exec_code']:
                formset = ToolParamFormset(request.POST, instance=tool)
                if formset.is_valid():
                    formset.save()
                    messages.success(request, 'ツールを保存しました。')
                    return redirect(reverse('update_tool', kwargs={'identifier': prompt.identifier, 'name': tool.name}))
                else:
                    messages.error(request, '入力エラーがあります。')
            elif tool.tool_type == 'mcp_client':
                _save_mcp_client_params(tool, param_form.cleaned_data if param_form else {})
                messages.success(request, 'ツールを保存しました。')
                return redirect(reverse('update_tool', kwargs={'identifier': prompt.identifier, 'name': tool.name}))
            else:
                messages.success(request, 'ツールを保存しました。')
                return redirect(reverse('prompt_tools', kwargs={'identifier': prompt.identifier}))
        else:
            if tool.tool_type == 'mcp_client' and param_form is None:
                param_form = McpClientToolParamForm(request.POST)
            messages.error(request, '入力エラーがあります。')
    else:
        form = ToolForm(instance=tool)
        if tool.tool_type in ['api', 'exec_code']:
            formset = ToolParamFormset(instance=tool)
        elif tool.tool_type == 'mcp_client':
            param_form = McpClientToolParamForm(initial=_get_mcp_client_initial(tool))
    return render(request, 'console/prompt_tool_edit.html', {
        'prompt': prompt,
        'form': form,
        'formset': formset,
        'param_form': param_form,
        'tool_type': tool.tool_type,
    })

def delete_tool(request, identifier, name):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    tool = Tool.objects.filter(prompt=prompt, name=name).first()
    if not tool:
        raise FileNotFoundError
    tool.delete()
    messages.success(request, 'ツールを削除しました。')
    return redirect(reverse('prompt_tools', kwargs={'identifier': prompt.identifier}))

def how_to_use(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    if request.method == 'POST':
        prev_use_chat_analytics = bool(prompt.use_chat_analytics)
        form = PromptHowToUseForm(request.POST, instance=prompt)
        if form.is_valid():
            next_use_chat_analytics = bool(form.cleaned_data.get('use_chat_analytics'))
            next_use_chat = bool(form.cleaned_data.get('use_chat'))
            is_turning_on = (not prev_use_chat_analytics) and next_use_chat_analytics
            if is_turning_on:
                group_profile = GroupProfile.objects.filter(group=prompt.group).first()
                is_paid_plan = bool(group_profile) and group_profile.effective_charge_plan != GroupProfile.CHARGE_PLAN_NO_CHARGE_PLAN
                log_config = Config.objects.filter(group=prompt.group, config_key='save_generation_log').first()
                save_generation_log_enabled = bool(log_config) and log_config.config_value == '1'
                if (not next_use_chat) or (not is_paid_plan) or (not save_generation_log_enabled):
                    messages.error(request, 'チャット分析を有効にするには、ナレッジチャットON、課金プラン、ログ保存ONの設定が必要です。' if settings.SAAS_FEATURES_ENABLED else 'チャット分析を有効にするには、ナレッジチャットON、ログ保存ONの設定が必要です。')
                else:
                    prompt = form.save()
                    if not _kick_chat_analytics_batch(prompt):
                        messages.warning(request, 'チャット分析の初回集計ジョブの起動に失敗しました。')
                    else:
                        messages.success(request, 'プロンプト使用設定を保存し、チャット分析の初回集計ジョブを起動しました。')
                    return redirect(reverse('prompt_how_to_use', kwargs={'identifier': prompt.identifier}))
            else:
                prompt = form.save()
                messages.success(request, 'プロンプト使用設定を保存しました。')
                return redirect(reverse('prompt_how_to_use', kwargs={'identifier': prompt.identifier}))
    else:
        form = PromptHowToUseForm(instance=prompt)
    return render(request, 'console/prompt_how_to_use.html', {
        'form': form,
        'prompt': prompt,
    })

def regenerate_api_key(request, identifier):
    if get_my_role(request) == 'CHAT_ONLY':
        raise PermissionDenied
    prompt = Prompt.objects.filter(identifier=identifier).first()
    if not checker(request.user).has_perm('console.view_prompt', prompt):
        raise PermissionDenied
    if request.method == 'POST':
        prompt.api_key = generate_api_key()
        prompt.save()
        messages.success(request, 'APIキーを再発行しました。')
        return redirect(reverse('prompt_how_to_use', kwargs={'identifier': prompt.identifier}))
    raise Http404("Requested page not found")
