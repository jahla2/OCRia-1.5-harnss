"""DeepSeek cloud client using OpenAI-compatible API. Tool schema identical to ollama_client."""
import json
import urllib.request
from .ollama_client import TOOLS

_API_URL = "https://api.deepseek.com/chat/completions"
_MAX_RESPONSE = 512 * 1024


def _to_openai_tools(tools):
    """TOOLS already use OpenAI function schema; pass through unchanged."""
    return tools


def _build_vision_user_message(text: str, image_b64: str) -> dict:
    """Build an OpenAI-compatible user message with text + inline image."""
    return {
        "role": "user",
        "content": [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + image_b64}},
        ],
    }


def deepseek_vision(prompt: str, image_b64: str, api_key: str, timeout: int = 30) -> str:
    """
    Send a single vision request (no tools) — used for OCR correction.
    Returns the assistant text response.
    """
    if not api_key:
        raise ValueError("DeepSeek API key not configured")
    payload = {
        "model": "deepseek-flash",
        "messages": [_build_vision_user_message(prompt, image_b64)],
        "stream": False,
        "max_tokens": 1024,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        _API_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key,
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        raise ValueError("Vision response too large")
    body = json.loads(raw)
    return body["choices"][0]["message"].get("content") or ""


def deepseek_chat(model, messages, timeout, api_key):
    if not api_key:
        raise ValueError("DeepSeek API key not configured")
    payload = {
        "model": model,
        "messages": messages,
        "tools": _to_openai_tools(TOOLS),
        "tool_choice": "auto",
        "stream": False,
    }
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        _API_URL,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + api_key,
        },
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        raise ValueError("Model response too large")
    body = json.loads(raw)
    # Normalise to Ollama response shape expected by agent_graph.py
    choice = body["choices"][0]
    msg = choice["message"]
    tool_calls = msg.get("tool_calls") or []
    # Convert OpenAI tool_calls → Ollama tool_calls shape
    ollama_tool_calls = []
    for tc in tool_calls:
        fn = tc["function"]
        args = fn.get("arguments", "{}")
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        ollama_tool_calls.append({
            "id": tc.get("id", ""),
            "type": "function",
            "function": {"name": fn["name"], "arguments": args},
        })
    return {
        "message": {
            "role": "assistant",
            "content": msg.get("content") or "",
            "tool_calls": ollama_tool_calls,
        },
        "done_reason": choice.get("finish_reason", "stop"),
    }
