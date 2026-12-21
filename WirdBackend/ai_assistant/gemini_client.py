"""
Thin wrapper over the google-genai SDK: one Gemini request (a "turn") per call. The tool loop lives in service.py so that
the number of rounds and the contest the tools run against stay under our control (automatic function calling is off),
and tests replace `generate` instead of touching the network.
"""
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from django.conf import settings
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)


class GeminiError(Exception):
    """The request to Gemini failed (network, timeout, quota, blocked or empty answer...)"""


@dataclass
class ToolCall:
    name: str
    args: dict
    id: str | None = None


@dataclass
class ModelTurn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    content: Any = None  # the model's content as the SDK returned it, it has to be sent back untouched with the tool results


def text_content(role, text):
    """role is 'user' or 'model'"""
    return types.Content(role=role, parts=[types.Part(text=text)])


def tool_results_content(results):
    """results: [(ToolCall, dict)] answering the calls of one model turn"""
    return types.Content(role="user", parts=[
        types.Part.from_function_response(name=call.name, response=response, id=call.id) for call, response in results])


@lru_cache(maxsize=1)
def _client(api_key):
    # no SDK retries: a failed request is refunded and the user simply asks again, retrying would eat the time budget
    return genai.Client(api_key=api_key, http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)))


def generate(system_prompt, contents, tools, allow_tools=True, timeout_seconds=None):
    """
    Runs one model request. `tools` is a list of {"name", "description", "parameters_json_schema"} declarations;
    allow_tools=False forbids the model to call them (to force a final text answer).
    """
    timeout_seconds = timeout_seconds or settings.GEMINI_TIMEOUT_SECONDS
    config = types.GenerateContentConfig(
        system_instruction=system_prompt,
        tools=[types.Tool(function_declarations=[types.FunctionDeclaration(**tool) for tool in tools])],
        tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(
            mode=types.FunctionCallingConfigMode.AUTO if allow_tools else types.FunctionCallingConfigMode.NONE)),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        temperature=0.2,
        http_options=types.HttpOptions(timeout=max(int(timeout_seconds * 1000), 1000)))
    try:
        response = _client(settings.GEMINI_API_KEY).models.generate_content(
            model=settings.GEMINI_MODEL, contents=contents, config=config)
    except Exception as error:  # the SDK raises its own APIError, httpx timeouts, connection errors...
        logger.warning("Gemini request failed: %s: %s", type(error).__name__, error)
        raise GeminiError(str(error)) from error

    content = response.candidates[0].content if response.candidates else None
    parts = (content.parts if content else None) or []
    calls = [ToolCall(part.function_call.name, dict(part.function_call.args or {}), part.function_call.id)
             for part in parts if part.function_call]
    text = "".join(part.text for part in parts if part.text and not part.thought).strip()
    if not text and not calls:
        finish_reason = response.candidates[0].finish_reason if response.candidates else None
        logger.warning("Gemini returned no answer (finish reason: %s)", finish_reason)
        raise GeminiError(f"empty answer from Gemini (finish reason: {finish_reason})")
    return ModelTurn(text=text, tool_calls=calls, content=content)
