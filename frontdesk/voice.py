"""Talking in the browser with a natural voice.

One spoken turn has three steps: hearing (speech to text), thinking (the same brain as the typed
chat), and speaking (text to speech). Some AIs do all three in one go, which is a little faster.
Keeping the steps apart means the guardrails can still read every reply before anyone hears it.

This uses the OpenRouter key the owner already connected. With another AI company, or in demo
mode, the browser's own plainer voice is used instead.
"""

import re
from collections.abc import AsyncIterator

import httpx

from . import guardrails, providers, security

API = "https://openrouter.ai/api/v1/audio"
HEAR = "inworld/inworld-stt-1.5"
SPEAK, VOICE = "inworld/inworld-tts-2-flash", "Abby"
FORMATS = {"audio/webm": "webm", "audio/mp4": "m4a", "audio/ogg": "ogg", "audio/wav": "wav"}
MOST_BYTES = 2_000_000     # about a minute, even from a browser that hardly compresses
LETTERS = re.compile(r"\b[A-Z0-9]{6}\b")


def ready(business_id: int) -> bool:
    settings = security.connection(business_id, "ai")
    return settings is not None and settings["provider"] == "openrouter"


def spoken(text: str) -> str:
    """The same reply, written so that it sounds right. "PMT74J" becomes "P, M, T, 7, 4, J"."""
    text = guardrails.EMAIL.sub(lambda m: m[0].replace("@", " at ").replace(".", " dot "), text)
    text = LETTERS.sub(lambda m: m[0] if m[0].isdigit() else ", ".join(m[0]), text)
    text = re.sub(r"\b0(\d:\d\d)\b", r"\1", text)   # "09:00" would be read as "zero nine"
    text = re.sub(r"https?://(?:www\.)?", "", text)
    return " ".join(re.sub(r"[*_#`|]+", " ", text).split())


def _headers(business_id: int) -> dict[str, str]:
    settings = security.connection(business_id, "ai")
    if not settings or settings["provider"] != "openrouter":
        raise providers.ProviderError("A natural voice needs an OpenRouter key.")
    return {"Authorization": f"Bearer {settings['key']}"}


async def hear(business_id: int, audio: str, kind: str) -> str:
    """Turns a short recording (as base64) into text."""
    headers = _headers(business_id)
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            reply = await client.post(f"{API}/transcriptions", headers=headers, json={
                "model": HEAR, "input_audio": {"data": audio, "format": kind}})
    except httpx.HTTPError:
        raise providers.ProviderError("The voice service could not be reached.") from None
    if reply.status_code >= 400:
        raise providers.ProviderError(f"The voice service answered with an error ({reply.status_code}).")
    return str(reply.json().get("text") or "").strip()


async def speak(business_id: int, text: str) -> AsyncIterator[bytes]:
    """Sends the sound on piece by piece, so it starts playing before all of it is made."""
    client = httpx.AsyncClient(timeout=20)
    try:
        request = client.build_request("POST", f"{API}/speech", headers=_headers(business_id), json={
            "model": SPEAK, "voice": VOICE, "input": spoken(text)[:1500], "response_format": "mp3"})
        reply = await client.send(request, stream=True)
        if reply.status_code >= 400:
            raise providers.ProviderError(f"The voice service answered with an error ({reply.status_code}).")
    except httpx.HTTPError:
        await client.aclose()
        raise providers.ProviderError("The voice service could not be reached.") from None
    except providers.ProviderError:
        await client.aclose()
        raise

    async def pieces() -> AsyncIterator[bytes]:
        try:
            async for piece in reply.aiter_bytes():
                yield piece
        finally:
            await reply.aclose()
            await client.aclose()
    return pieces()
