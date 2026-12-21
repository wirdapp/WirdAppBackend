"""
Thin wrapper over the official openai SDK: one Chat Completions request (a "turn") per call. The tool loop lives in
service.py so that the number of rounds and the contest the tools run against stay under our control (we execute the
tool calls ourselves), and tests replace `generate` or point OPENAI_BASE_URL (read by the SDK) to a fake server.

Chat Completions is stateless: every request carries the whole conversation, and `store=False` asks OpenAI not to keep
the completion. A tool round is replayed as an assistant message with `tool_calls` followed by one `tool` message per call.
"""
import json
import logging
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

import openai
from django.conf import settings

logger = logging.getLogger(__name__)

MAX_LOGGED_ERROR_CHARS = 300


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


def text_message(role, text):
    """role is 'user' or 'assistant'"""
    return {"role": role, "content": text}


def tool_results_messages(results):
    """results: [(ToolCall, dict)] answering the calls of one model turn, one `tool` message per call"""
    return [{"role": "tool", "tool_call_id": call.id, "content": json.dumps(response, ensure_ascii=False, default=str)}
            for call, response in results]


@lru_cache(maxsize=1)
def _client(api_key, base_url):
    # no SDK retries: a failed request is refunded and the user simply asks again, retrying would eat the time budget.
    # base_url (None: the SDK default) is part of the cache key so that a changed key or endpoint gets a new client.
    return openai.OpenAI(api_key=api_key, base_url=base_url, max_retries=0)


def _safe_message(error):
    """A short single-line description of an error for the logs, with anything that looks like an API key removed"""
    text = " ".join(str(error).split())
    key = settings.OPENAI_API_KEY
    if key:
        text = text.replace(key, "***")
    text = re.sub(r"sk-[A-Za-z0-9_\-*.]+", "sk-***", text)
    return text[:MAX_LOGGED_ERROR_CHARS]


def _describe(error):
    details = [type(error).__name__]
    if isinstance(error, openai.APIStatusError):
        details.append(f"status={error.status_code}")
        if getattr(error, "code", None):
            details.append(f"code={_safe_message(error.code)[:60]}")
    return " ".join(details)


def _parse_arguments(raw):
    """Returns (arguments, error): the model sends the arguments as a JSON string that may be empty or malformed"""
    if raw is None or not str(raw).strip():
        return {}, None
    try:
        arguments = json.loads(raw)
    except ValueError:
        return {}, "The tool arguments were not valid JSON. Call the tool again with a valid JSON object."
    if not isinstance(arguments, dict):
        return {}, "The tool arguments must be a JSON object. Call the tool again with a valid JSON object."
    return arguments, None


def generate(system_prompt, messages, tools, allow_tools=True, timeout_seconds=None):
    """
    Runs one model request. `tools` is a list of {"name", "description", "parameters"} declarations (`parameters` is a
    JSON schema); allow_tools=False forbids the model to call them (to force a final text answer).
    Any failure of the SDK is raised as LLMError, whose message never contains the upstream error.
    """
    timeout_seconds = timeout_seconds or settings.AI_TIMEOUT_SECONDS
    try:
        client = _client(settings.OPENAI_API_KEY, os.environ.get("OPENAI_BASE_URL") or None)
        response = client.chat.completions.create(
            model=settings.OPENAI_MODEL,
            messages=[{"role": "system", "content": system_prompt}, *messages],
            tools=[{"type": "function", "function": tool} for tool in tools],
            tool_choice="auto" if allow_tools else "none",
            store=False,
            timeout=max(float(timeout_seconds), 1.0))
        choice = response.choices[0] if response.choices else None
        message = choice.message if choice else None
        text = ((message.content if message else None) or "").strip()
        calls, replay = [], []
        for call in (message.tool_calls if message else None) or []:
            if call.type != "function":
                continue
            arguments, problem = _parse_arguments(call.function.arguments)
            calls.append(ToolCall(call.function.name, arguments, call.id, problem))
            replay.append({"id": call.id, "type": "function",
                           "function": {"name": call.function.name, "arguments": call.function.arguments or "{}"}})
    except Exception as error:  # the SDK raises its own OpenAIError family, anything else is unexpected but just as fatal
        logger.warning("OpenAI request failed: %s: %s", _describe(error), _safe_message(error))
        raise LLMError(_describe(error)) from None

    if not text and not calls:
        finish_reason = choice.finish_reason if choice else None
        logger.warning("OpenAI returned no answer (finish reason: %s)", finish_reason)
        raise LLMError(f"empty answer from the model (finish reason: {finish_reason})")
    assistant_message = {"role": "assistant", "content": text or None}
    if replay:
        assistant_message["tool_calls"] = replay
    return ModelTurn(text=text, tool_calls=calls, message=assistant_message)
