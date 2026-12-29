"""Which AI answers. The rest of the app does not care which company it comes from."""

from typing import Any

import httpx
from pydantic_ai.models import Model

PROVIDERS: dict[str, dict[str, str]] = {
    "anthropic": {"name": "Claude", "model": "claude-opus-5-6",
                  "keys": "https://platform.claude.com/settings/keys"},
    "openai": {"name": "OpenAI", "model": "", "keys": "https://platform.openai.com/api-keys"},
    "google": {"name": "Google Gemini", "model": "", "keys": "https://aistudio.google.com/apikey"},
    "openrouter": {"name": "OpenRouter", "model": "anthropic/claude-opus-5.6",
                   "keys": "https://openrouter.ai/settings/keys"},
}


class ProviderError(Exception):
    pass


def build(settings: dict[str, Any], model: str = "") -> Model:
    provider, key = settings["provider"], settings["key"]
    model = model or settings["model"]
    if provider == "anthropic":
        from pydantic_ai.models.anthropic import AnthropicModel
        from pydantic_ai.providers.anthropic import AnthropicProvider
        return AnthropicModel(model, provider=AnthropicProvider(api_key=key))
    if provider == "openai":
        from pydantic_ai.models.openai import OpenAIResponsesModel
        from pydantic_ai.providers.openai import OpenAIProvider
        return OpenAIResponsesModel(model, provider=OpenAIProvider(api_key=key))
    if provider == "google":
        from pydantic_ai.models.google import GoogleModel
        from pydantic_ai.providers.google import GoogleProvider
        return GoogleModel(model, provider=GoogleProvider(api_key=key))
    if provider == "openrouter":
        from pydantic_ai.models.openrouter import OpenRouterModel
        from pydantic_ai.providers.openrouter import OpenRouterProvider
        return OpenRouterModel(model, provider=OpenRouterProvider(api_key=key))
    raise ProviderError("Unknown AI provider.")


async def models(provider: str, key: str) -> list[str]:
    """Ask the provider which models this key can use. Also proves that the key works."""
    async with httpx.AsyncClient(timeout=20) as client:
        try:
            if provider == "anthropic":
                reply = await client.get("https://api.anthropic.com/v1/models?limit=100", headers={
                    "x-api-key": key, "anthropic-version": "2023-06-01"})
            elif provider == "openai":
                reply = await client.get("https://api.openai.com/v1/models",
                                         headers={"Authorization": f"Bearer {key}"})
            elif provider == "google":
                reply = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                    headers={"x-goog-api-key": key})
            elif provider == "openrouter":
                # The model list is public, so check the key separately.
                check = await client.get("https://openrouter.ai/api/v1/key",
                                         headers={"Authorization": f"Bearer {key}"})
                reply = check if check.status_code >= 400 \
                    else await client.get("https://openrouter.ai/api/v1/models")
            else:
                raise ProviderError("Unknown AI provider.")
        except httpx.HTTPError:
            raise ProviderError("Could not reach the AI provider. Try again.") from None
    if reply.status_code in (400, 401, 403):
        raise ProviderError("That key was not accepted. Check that you copied all of it.")
    if reply.status_code >= 400:
        raise ProviderError(f"The AI provider answered with an error ({reply.status_code}).")
    data = reply.json()
    if provider == "google":
        return sorted(m["name"].removeprefix("models/") for m in data.get("models", [])
                      if "generateContent" in m.get("supportedGenerationMethods", []))
    if provider == "openrouter":
        # Booking needs tools, so hide models that cannot use them.
        return sorted(m["id"] for m in data["data"] if "tools" in m.get("supported_parameters", []))
    skip = ("embedding", "whisper", "tts", "image", "transcribe", "realtime", "moderation", "dall", "sora", "live")
    return sorted(m["id"] for m in data["data"] if not any(s in m["id"] for s in skip))
