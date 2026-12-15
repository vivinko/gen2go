from fastapi import Depends
from langchain_openai import ChatOpenAI, AzureChatOpenAI
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_anthropic import ChatAnthropic
from langchain_community.chat_models.llamacpp import ChatLlamaCpp
from typing import Optional, Any, Sequence, Type
try:
    from pydantic import BaseModel
except Exception:  # pragma: no cover
    BaseModel = None  # type: ignore
import json
import os
from database import Prompt
from config import settings
from util.log_util import LogUtil

class ModelUtil(object):
    def __init__(self, log_util: LogUtil=Depends(LogUtil)):
        self.log_util = log_util
        self.logger = self.log_util.get_logger()

    def get_model(
        self,
        prompt: Prompt,
        config: dict,
        temperature: float,
        max_tokens: Optional[int] = None,
        effort: Optional[str] = None,
        tools: Optional[Sequence[Any]] = None,
        output_schema: Optional[Type[Any]] = None,
        enforce_json: bool = False,
    ) -> Optional[dict]:
        model_api_key_mode = 'HOSTED'
        is_system2human = False
        is_no_system = False
        is_custom_model = False
        llm = None
        context_window = None

        if prompt.custom_model_name != '' and prompt.ai_models.consumption_credits_ft is not None:
            ai_model_name = prompt.custom_model_name
            is_custom_model = True
        else:
            ai_model_name = prompt.ai_models.ai_model_name

        try:
            options = json.loads(prompt.ai_models.options)
        except json.decoder.JSONDecodeError as e:
            options = {}

        if prompt.ai_models.ai_model_class == 'OPENAI':
            api_key = settings.OPENAI_API_KEY
            if 'openai_api_key' in config:
                api_key = config['openai_api_key']
                model_api_key_mode = 'SELF_KEY'
            llm = ChatOpenAI(
                api_key=api_key,
                model=ai_model_name,
            )
            if 'temperature' not in options or options['temperature'] == True:
                llm.temperature = temperature
            if 'max_tokens' not in options or options['max_tokens'] == True:
                llm.max_tokens = max_tokens
            if 'reasoning' in options:
                if effort is None:
                    effort = options['reasoning']['default_effort'] if 'default_effort' in options['reasoning'] else None
                if effort:
                    llm.reasoning = {
                        'effort': effort,  # 'low', 'medium', or 'high'
                        'summary': 'auto',  # 'detailed', 'auto', or None
                    }
                llm.output_version = 'responses/v1'
        elif prompt.ai_models.ai_model_class == 'OPENAI_REASONING':
            self.logger.info('OPENAI_REASONING')
            api_key = settings.OPENAI_API_KEY
            if 'openai_api_key' in config:
                api_key = config['openai_api_key']
                model_api_key_mode = 'SELF_KEY'
            reasoning = {
                'effort': 'medium',  # 'low', 'medium', or 'high'
                'summary': 'auto',  # 'detailed', 'auto', or None
            }
            self.logger.info(options)
            is_no_system = True
            llm = ChatOpenAI(
                api_key=api_key,
                model=ai_model_name,
                reasoning=reasoning,
                output_version='responses/v1',
            )
            if options['temperature']:
                llm.temperature = temperature
            if options['max_tokens']:
                llm.max_tokens = max_tokens
        elif prompt.ai_models.ai_model_class == 'AZURE_OPENAI':
            api_key = settings.AZURE_OPENAI_API_KEY
            azure_endpoint = settings.AZURE_OPENAI_ENDPOINT
            azure_deployment = options['azure_deployment']
            if 'azure_openai_api_key' in config and 'azure_openai_endpoint' in config and 'azure_openai_deployment_name' in config:
                api_key = config['azure_openai_api_key']
                azure_endpoint = config['azure_openai_endpoint']
                azure_deployment = config['azure_openai_deployment_name']
                model_api_key_mode = 'SELF_KEY'
            llm = AzureChatOpenAI(
                api_key=api_key,
                azure_endpoint=azure_endpoint,
                azure_deployment=azure_deployment,
                api_version='2023-07-01-preview',
                model=ai_model_name,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        elif prompt.ai_models.ai_model_class == 'GOOGLE':
            is_system2human = True
            api_key = settings.GOOGLE_API_KEY
            if 'google_api_key' in config:
                api_key = config['google_api_key']
                model_api_key_mode = 'SELF_KEY'
            llm = ChatGoogleGenerativeAI(
                google_api_key=api_key,
                model=ai_model_name,
                temperature=temperature,
                #convert_system_message_to_human=True,
            )
        elif prompt.ai_models.ai_model_class == 'ANTHROPIC':
            is_system2human = True
            api_key = settings.ANTHROPIC_API_KEY
            if 'anthoropic_api_key' in config:
                api_key = config['anthoropic_api_key']
                model_api_key_mode = 'SELF_KEY'
            if max_tokens:
                llm = ChatAnthropic(
                    temperature=temperature,
                    anthropic_api_key=api_key,
                    model_name=ai_model_name,
                    max_tokens_to_sample=max_tokens,
                    model_kwargs=options,
                )
            else:
                llm = ChatAnthropic(
                    temperature=temperature,
                    anthropic_api_key=api_key,
                    model_name=ai_model_name,
                    model_kwargs=options,
                )
        elif prompt.ai_models.ai_model_class == 'LLAMA_CPP':
            model_path = os.path.join('vender', ai_model_name)
            self.logger.info(model_path)
            llm = ChatLlamaCpp(
                model_path=model_path,
                temperature=temperature,
            )
            context_window = 512

        # --- Tool mode / Structured output (JSON) enforcement ---
        # Tool mode: enable function/tool calling when supported by the LLM wrapper.
        if llm and tools:
            try:
                llm = llm.bind_tools(list(tools))
            except Exception as e:
                self.logger.warning('bind_tools is not supported for this model wrapper: %s', e)

        # Structured output: enforce that the final model output conforms to a schema (typically JSON).
        # When enforce_json=True and output_schema is provided, non-JSON / schema-invalid outputs should be treated as failures.
        structured_output_enabled = 'structured_output' in options and options['structured_output'] == True
        if llm and output_schema and structured_output_enabled:
            try:
                # LangChain will validate/parse into the provided schema (e.g., a Pydantic model).
                # NOTE: Some providers/models reject JSON schema; we only enable for known-compatible OpenAI/Azure models.
                llm = llm.with_structured_output(output_schema)
                self.logger.debug('Enabled structured_output with schema: %s', output_schema)
            except Exception as e:
                self.logger.warning('with_structured_output is not supported for this model wrapper: %s', e)
        elif llm and enforce_json and structured_output_enabled:
            # Best-effort fallback when no schema is provided.
            # NOTE: This is weaker than schema enforcement; prefer output_schema.
            try:
                if hasattr(llm, 'model_kwargs') and isinstance(llm.model_kwargs, dict):
                    llm.model_kwargs = {**llm.model_kwargs, 'response_format': {'type': 'json_object'}}
                else:
                    llm.model_kwargs = {'response_format': {'type': 'json_object'}}
                self.logger.debug('Enabled response_format json_object enforcement')
            except Exception as e:
                self.logger.warning('Could not set response_format json_object: %s', e)

        if llm:
            self.logger.info('llm: %s' % llm)
            return {
                'llm': llm,
                'model_api_key_mode': model_api_key_mode,
                'is_system2human': is_system2human,
                'is_no_system': is_no_system,
                'is_custom_model': is_custom_model,
                'context_window': context_window,
                'tool_mode_enabled': bool(tools),
                'structured_output_enabled': structured_output_enabled,
                'enforce_json': enforce_json,
            }
        else:
            return None
