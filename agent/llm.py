"""Minimal Ollama chat client with streaming, tool calls and thinking."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Callable

import httpx

from .system import ollama_help


class LLMError(RuntimeError):
    pass


@dataclass
class Reply:
    content: str = ""
    thinking: str = ""
    tool_calls: list[dict] = field(default_factory=list)  # [{"name":..., "arguments": {...}}]

    def as_message(self) -> dict:
        msg = {"role": "assistant", "content": self.content}
        if self.tool_calls:
            msg["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in self.tool_calls]
        return msg


class Ollama:
    def __init__(self, host: str = "http://127.0.0.1:11434", keep_alive: str = "15m", timeout: float = 600):
        self.no_tools: set[str] = set()  # models that turned out not to support tool calling
        self.host = host.rstrip("/")
        self.keep_alive = keep_alive
        self.client = httpx.Client(timeout=httpx.Timeout(timeout, connect=5))

    def ping(self) -> list[str]:
        """Return the installed model names, or raise LLMError if Ollama isn't reachable."""
        try:
            r = self.client.get(f"{self.host}/api/tags")
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise LLMError(f"Can't reach Ollama at {self.host} ({e}). Is it running? {ollama_help()}") from e
        return [m["name"] for m in r.json().get("models", [])]

    def chat(self, model: str, messages: list[dict], tools: list[dict] | None = None, *, think: bool = False,
             options: dict | None = None, on_token: Callable[[str], None] | None = None,
             on_thinking: Callable[[str], None] | None = None,
             should_stop: Callable[[], bool] | None = None) -> Reply:
        body = {"model": model, "messages": messages, "stream": True, "keep_alive": self.keep_alive,
                "options": options or {}}
        if tools:
            body["tools"] = tools
        if think:
            body["think"] = True
        for attempt in range(2):
            try:
                return self._chat_once(body, model, messages, tools, think, options, on_token, on_thinking, should_stop)
            except LLMError as e:
                # Ollama restarted or dropped the connection (e.g. while loading a model): wait and try once more,
                # but only if nothing was streamed yet, so the user never sees a half answer twice.
                if attempt == 0 and getattr(e, "retryable", False):
                    import time
                    time.sleep(4)
                    continue
                raise

    def _chat_once(self, body, model, messages, tools, think, options, on_token, on_thinking, should_stop) -> Reply:
        reply = Reply()
        try:
            with self.client.stream("POST", f"{self.host}/api/chat", json=body) as r:
                if r.status_code != 200:
                    r.read()
                    err = r.text
                    if tools and "does not support tools" in err:
                        # Chat-only model: answer without plugins rather than failing.
                        self.no_tools.add(model)
                        return self.chat(model, messages, None, think=think, options=options, on_token=on_token,
                                         on_thinking=on_thinking, should_stop=should_stop)
                    if think and "does not support thinking" in err:
                        return self.chat(model, messages, tools, think=False, options=options, on_token=on_token,
                                         on_thinking=on_thinking, should_stop=should_stop)
                    raise LLMError(f"Ollama error {r.status_code}: {err[:500]}")
                for line in r.iter_lines():
                    if should_stop and should_stop():
                        break
                    if not line:
                        continue
                    chunk = json.loads(line)
                    if "error" in chunk:
                        raise LLMError(chunk["error"])
                    msg = chunk.get("message") or {}
                    if msg.get("thinking"):
                        reply.thinking += msg["thinking"]
                        on_thinking and on_thinking(msg["thinking"])
                    if msg.get("content"):
                        reply.content += msg["content"]
                        on_token and on_token(msg["content"])
                    for call in msg.get("tool_calls") or []:
                        fn = call.get("function", {})
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except json.JSONDecodeError:
                                args = {"_raw": args}
                        reply.tool_calls.append({"name": fn.get("name", ""), "arguments": args})
                    if chunk.get("done"):
                        break
        except httpx.HTTPError as e:
            err = LLMError(f"Lost connection to Ollama: {e or type(e).__name__}. If this keeps happening, the GPU may be "
                           f"out of memory: try a smaller num_ctx in settings, or a smaller model (local-agent model).")
            err.retryable = not reply.content and not reply.thinking and not reply.tool_calls
            raise err from e
        return reply
