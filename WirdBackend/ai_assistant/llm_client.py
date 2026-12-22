"""
One Chat Completions request (a "turn") per call to the openai SDK, the tool loop lives in service.py. The API is
stateless: every request carries the whole conversation (`store=False`), a tool round being an assistant message with
`tool_calls` followed by one `tool` message per call. The SDK reads OPENAI_BASE_URL, point it to a fake server offline.
"""
import json
import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache

import openai
from django.conf import settings

logger = logging.getLogger(__name__)

MAX_LOGGED_ERROR_CHARS = 300
MAX_TOOL_CALLS_PER_TURN = 4  # the calls the model makes at once beyond this are ignored


class LLMError(Exception):
    """The request to the model failed (network, timeout, quota, rate limit, bad key, blocked or empty answer...)"""


@dataclass
class ToolCall:
    name: str
    args: dict
    id: str
    error: str | None = None  # set when the arguments were not a valid JSON object: the tool must not run


@dataclass
class ModelTurn:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    # the assistant message to replay in the next request when there are tool calls
    message: dict = field(default_factory=dict)
    # prompt_tokens, completion_tokens and cached_tokens (the cached part of the prompt) of the request
    usage: dict = field(default_factory=dict)


def tool_results_messages(results):
    """results: [(ToolCall, dict)] answering the calls of one model turn, one `tool` message per call"""
    return [{"role": "tool", "tool_call_id": call.id, "content": json.dumps(response, ensure_ascii=False, default=str)}
            for call, response in results]


@lru_cache(maxsize=1)
def _client(api_key):
    # no SDK retries: a failed request is refunded and the user simply asks again, retrying would eat the time budget
    return openai.OpenAI(api_key=api_key, max_retries=0)


def _describe(error):
    """One line for the logs: the error class and message, anything that looks like an API key removed"""
    text = " ".join(f"{type(error).__name__}: {error}".split())
    if settings.OPENAI_API_KEY:
        text = text.replace(settings.OPENAI_API_KEY, "***")
    return re.sub(r"sk-[A-Za-z0-9_*.-]+", "sk-***", text)[:MAX_LOGGED_ERROR_CHARS]


def _parse_arguments(raw, cut):
    """Returns (arguments, error): the model sends the arguments as a JSON string that may be empty or malformed
    (`cut`: the reply stopped at the output token limit, so the arguments are incomplete)"""
    if raw is None or not str(raw).strip():
        return {}, None
    try:
        arguments = json.loads(raw)
    except ValueError:
        if cut:
            return {}, "Your reply was cut before the tool arguments were complete. Call the tool again with less data."
        return {}, "The tool arguments were not valid JSON. Call the tool again with a valid JSON object."
    if not isinstance(arguments, dict):
        return {}, "The tool arguments must be a JSON object. Call the tool again with a valid JSON object."
    return arguments, None


def generate(system_prompt, messages, tools, allow_tools=True, timeout_seconds=None):
    """
    Runs one model request. `tools` is a list of {"name", "description", "parameters"} declarations (`parameters` is a
    JSON schema); allow_tools=False forbids the model to call them (to force a final text answer).
    Any failure of the request, or an answer without text nor tool call, is raised as LLMError.
    """
    timeout_seconds = timeout_seconds or settings.AI_TIMEOUT_SECONDS
    options = {"reasoning_effort": settings.OPENAI_REASONING_EFFORT} if settings.OPENAI_REASONING_EFFORT else {}
    try:
        response = _client(settings.OPENAI_API_KEY).chat.completions.create(
            model=settings.OPENAI_MODEL,
            messages=[{"role": "system", "content": system_prompt}, *messages],
            tools=[{"type": "function", "function": tool} for tool in tools],
            tool_choice="auto" if allow_tools else "none",
            max_completion_tokens=settings.AI_MAX_OUTPUT_TOKENS,
            store=False,
            timeout=max(float(timeout_seconds), 1.0),
            **options)
    except Exception as error:  # the SDK raises its own OpenAIError family, anything else is just as fatal
        logger.warning("OpenAI request failed: %s", _describe(error))
        raise LLMError(type(error).__name__) from None

    # the SDK does not validate what the server sent, so a malformed answer may lack any of these attributes
    choice = (getattr(response, "choices", None) or [None])[0]
    message = getattr(choice, "message", None)
    text = (getattr(message, "content", None) or "").strip()
    finish_reason = getattr(choice, "finish_reason", None)
    if finish_reason == "length":
        logger.warning("OpenAI reply cut at the output token limit")
    calls, replay = [], []
    for call in (getattr(message, "tool_calls", None) or [])[:MAX_TOOL_CALLS_PER_TURN]:
        if call.type != "function":
            continue
        arguments, problem = _parse_arguments(call.function.arguments, finish_reason == "length")
        calls.append(ToolCall(call.function.name, arguments, call.id, problem))
        replay.append({"id": call.id, "type": "function",
                       "function": {"name": call.function.name, "arguments": call.function.arguments or "{}"}})
    if not text and not calls:
        logger.warning("OpenAI returned no answer (finish reason: %s)", finish_reason)
        raise LLMError(f"empty answer from the model (finish reason: {finish_reason})")
    assistant_message = {"role": "assistant", "content": text or None}
    if replay:
        assistant_message["tool_calls"] = replay
    usage = getattr(response, "usage", None)
    cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0)
    return ModelTurn(text=text, tool_calls=calls, message=assistant_message,
                     usage={"prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
                            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
                            "cached_tokens": cached or 0})
