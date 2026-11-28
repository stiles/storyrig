"""ElevenLabs adapter using the timestamp-capable text-to-speech endpoint.

Verified against elevenlabs SDK 2.80.0:
``client.text_to_speech.convert_with_timestamps(voice_id, text=..., ...)``
returns ``audio_base_64`` plus ``alignment`` and ``normalized_alignment``.
``previous_text`` and ``next_text`` are optional continuity context.
"""

from __future__ import annotations

import base64
import binascii
import time
from collections.abc import Callable
from typing import Any

import httpx

from storyrig.alignment import parse_alignment
from storyrig.providers.base import (
    AmbiguousProviderError,
    ProviderAuthError,
    ProviderError,
    ProviderRequestError,
    ProviderResponseError,
    SynthesisRequest,
    SynthesisResult,
)

# Response headers worth keeping as usage metadata. None contain credentials.
_USAGE_HEADERS = {
    "request-id": "request_id",
    "character-cost": "character_cost",
    "x-character-count": "character_count",
}


class ElevenLabsProvider:
    name = "elevenlabs"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: Any = None,
        max_attempts: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if client is None:
            if not api_key:
                raise ProviderAuthError(
                    "ELEVENLABS_API_KEY is not set. Export it or add it to a .env file "
                    "(see .env.example). Run `storyrig doctor` to check your setup."
                )
            from elevenlabs.client import ElevenLabs

            client = ElevenLabs(api_key=api_key)
        self._client = client
        self._max_attempts = max(1, max_attempts)
        self._sleep = sleep

    def synthesize(self, request: SynthesisRequest) -> SynthesisResult:
        response = self._call_with_retry(request)
        data = getattr(response, "data", response)
        headers = getattr(response, "headers", None) or {}

        encoded = getattr(data, "audio_base_64", None)
        if not isinstance(encoded, str) or not encoded:
            raise ProviderResponseError("ElevenLabs response contains no audio.")
        try:
            audio = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ProviderResponseError("ElevenLabs response audio is not valid base64.") from exc
        if not audio:
            raise ProviderResponseError("ElevenLabs response audio is empty.")

        alignment = parse_alignment(getattr(data, "alignment", None), label="alignment")
        normalized_raw = getattr(data, "normalized_alignment", None)
        normalized = (
            parse_alignment(normalized_raw, label="normalized alignment")
            if normalized_raw is not None
            else None
        )

        usage = {
            name: headers[header]
            for header, name in _USAGE_HEADERS.items()
            if headers.get(header) is not None
        }
        return SynthesisResult(
            audio=audio, alignment=alignment, normalized_alignment=normalized, usage=usage
        )

    def _call_with_retry(self, request: SynthesisRequest) -> Any:
        """Retry only failures where the request was certainly not processed."""
        attempt = 1
        while True:
            try:
                return self._call(request)
            except _NotProcessed as exc:
                if attempt >= self._max_attempts:
                    raise ProviderError(
                        f"ElevenLabs request failed after {attempt} attempts: {exc}"
                    ) from exc.__cause__
                self._sleep(min(2.0 * attempt, 10.0))
                attempt += 1

    def _call(self, request: SynthesisRequest) -> Any:
        from elevenlabs.core.api_error import ApiError
        from elevenlabs.core.parse_error import ParsingError

        kwargs: dict[str, Any] = {
            "voice_id": request.voice_id,
            "text": request.text,
            "model_id": request.model,
            "output_format": request.output_format,
            # The SDK retries twice by default; Storyrig decides retries itself.
            "request_options": {"max_retries": 0},
        }
        if request.settings:
            from elevenlabs.types import VoiceSettings

            kwargs["voice_settings"] = VoiceSettings(**request.settings)
        if request.language_code:
            kwargs["language_code"] = request.language_code
        if request.seed is not None:
            kwargs["seed"] = request.seed
        if request.previous_text is not None:
            kwargs["previous_text"] = request.previous_text
        if request.next_text is not None:
            kwargs["next_text"] = request.next_text
        if request.pronunciation_dictionaries:
            from elevenlabs.types import PronunciationDictionaryVersionLocator

            kwargs["pronunciation_dictionary_locators"] = [
                PronunciationDictionaryVersionLocator(
                    pronunciation_dictionary_id=d["id"], version_id=d.get("version_id")
                )
                for d in request.pronunciation_dictionaries
            ]

        tts = self._client.text_to_speech
        call = getattr(getattr(tts, "with_raw_response", None), "convert_with_timestamps", None)
        if call is None:
            call = tts.convert_with_timestamps
        try:
            return call(**kwargs)
        except ApiError as exc:
            raise _translate_api_error(exc, request) from exc
        except ParsingError as exc:
            raise ProviderResponseError(
                "ElevenLabs returned a response the SDK could not parse. The request may "
                "have been billed, so it was not retried."
            ) from exc
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # The connection was never established, so nothing was billed.
            raise _NotProcessed(f"could not connect ({type(exc).__name__})") from exc
        except httpx.HTTPError as exc:
            raise AmbiguousProviderError(
                f"ElevenLabs request was interrupted ({type(exc).__name__}). It may have "
                "been processed and billed, so it was not retried. Check your usage, then "
                "run the command again."
            ) from exc


class _NotProcessed(Exception):
    """Internal: a failure that is safe to retry."""


def _detail(body: Any) -> str:
    if isinstance(body, dict):
        detail = body.get("detail", body)
        if isinstance(detail, dict):
            return str(detail.get("message") or detail.get("status") or detail)
        return str(detail)
    return str(body)[:300] if body else "no details"


def _translate_api_error(exc: Any, request: SynthesisRequest) -> Exception:
    status = exc.status_code
    detail = _detail(exc.body)
    if status in (401, 403):
        return ProviderAuthError(
            f"ElevenLabs rejected the credentials or permissions (HTTP {status}): {detail}. "
            "Check ELEVENLABS_API_KEY."
        )
    if status == 404:
        return ProviderRequestError(
            f"ElevenLabs could not find voice '{request.voice_id}' or model "
            f"'{request.model}' (HTTP 404): {detail}"
        )
    if status == 429:
        return _NotProcessed(f"rate limited (HTTP 429): {detail}")
    if status is not None and 400 <= status < 500:
        return ProviderRequestError(f"ElevenLabs rejected the request (HTTP {status}): {detail}")
    return AmbiguousProviderError(
        f"ElevenLabs returned an unexpected response (HTTP {status}): {detail}. The request "
        "may have been billed, so it was not retried."
    )
