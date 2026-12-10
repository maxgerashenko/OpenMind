"""Configurable LLM clients for structured JSON analysis."""

from abc import ABC, abstractmethod
import asyncio
import json
import os
import tempfile
import re
from typing import Any

import httpx

from openmind.config import Settings


def extract_json_object(text: str) -> dict[str, Any]:
    """Parse a JSON object from raw text, stripping markdown code fences if present."""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Expected top-level JSON object from LLM response.")
    return parsed


class LLMClient(ABC):
    """Abstract JSON-capable LLM client."""

    provider_name: str

    @abstractmethod
    async def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        """Generate a structured JSON object response."""


class GeminiLLMClient(LLMClient):
    """Google Gemini REST API client."""

    provider_name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash", timeout: float = 45.0) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model}:generateContent"
        )
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, params={"key": self.api_key}, json=payload)
            resp.raise_for_status()
            data = resp.json()

        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text = "".join(part.get("text", "") for part in parts)
        return extract_json_object(text)


class OpenAICompatibleLLMClient(LLMClient):
    """OpenAI-compatible chat completions JSON client."""

    provider_name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini",
        base_url: str = "https://api.openai.com/v1",
        timeout: float = 45.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = data["choices"][0]["message"]["content"]
        return extract_json_object(content)


class OllamaLLMClient(LLMClient):
    """Local Ollama chat JSON client."""

    provider_name = "ollama"

    def __init__(
        self,
        model: str = "llama3.1",
        base_url: str = "http://localhost:11434",
        timeout: float = 60.0,
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        url = f"{self.base_url}/api/chat"
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        content = data["message"]["content"]
        return extract_json_object(content)


class ClaudeCodeLLMClient(LLMClient):
    """Claude Code CLI (`claude -p`) on the user's own Claude subscription.

    Runs headless with no tools and no saved session. API-key variables are removed from the
    child's environment on purpose: with one set, the CLI would bill the API instead of using
    the subscription login (or the CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`).
    """

    provider_name = "claude_code"

    def __init__(self, binary: str = "claude", model: str = "", timeout: float = 300.0) -> None:
        self.binary = binary
        self.model = model
        self.timeout = timeout

    def _command(self, system_prompt: str) -> list[str]:
        cmd = [
            self.binary, "-p", "--output-format", "json", "--no-session-persistence",
            "--tools", "", "--disable-slash-commands", "--system-prompt", system_prompt,
        ]
        if self.model:
            cmd += ["--model", self.model]
        return cmd

    async def complete_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        env = {k: v for k, v in os.environ.items() if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}
        with tempfile.TemporaryDirectory() as cwd:  # no project files or CLAUDE.md in reach
            proc = await asyncio.create_subprocess_exec(
                *self._command(system_prompt), cwd=cwd, env=env,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                out, err = await asyncio.wait_for(
                    proc.communicate(user_prompt.encode()), timeout=self.timeout
                )
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                raise RuntimeError(f"claude timed out after {self.timeout:.0f}s")
        if proc.returncode != 0:
            raise RuntimeError(f"claude exited {proc.returncode}: {err.decode(errors='replace')[:300]}")
        envelope = json.loads(out.decode())
        if envelope.get("is_error"):
            raise RuntimeError(f"claude error: {str(envelope.get('result'))[:300]}")
        return extract_json_object(str(envelope.get("result", "")))


def build_llm_client(settings: Settings) -> LLMClient | None:
    """Instantiate the configured LLM client, or None for deterministic heuristic mode."""
    provider = settings.llm_provider.lower()
    if provider == "gemini" and settings.gemini_api_key:
        return GeminiLLMClient(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
        )
    if provider == "openai" and settings.openai_api_key:
        return OpenAICompatibleLLMClient(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            base_url=settings.openai_base_url,
        )
    if provider == "claude_code":
        return ClaudeCodeLLMClient(
            binary=settings.claude_bin, model=settings.claude_model, timeout=settings.claude_timeout
        )
    if provider == "ollama":
        return OllamaLLMClient(
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
        )
    return None
