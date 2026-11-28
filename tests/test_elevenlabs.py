from types import SimpleNamespace

import httpx
import pytest
from conftest import FakeSDKClient, sdk_response
from elevenlabs.core.api_error import ApiError

from storyrig.providers.base import (
    AmbiguousProviderError,
    ProviderAuthError,
    ProviderError,
    ProviderRequestError,
    ProviderResponseError,
    SynthesisRequest,
)
from storyrig.providers.elevenlabs import ElevenLabsProvider

REQUEST = SynthesisRequest(
    provider="elevenlabs",
    model="eleven_multilingual_v2",
    voice_id="voice-123",
    text="Hi",
    output_format="mp3_44100_128",
)


def provider(*outcomes, **kwargs):
    client = FakeSDKClient(*outcomes)
    return ElevenLabsProvider(client=client, sleep=lambda _: None, **kwargs), client


def test_missing_credentials_give_an_actionable_error():
    with pytest.raises(ProviderAuthError, match="ELEVENLABS_API_KEY is not set"):
        ElevenLabsProvider(api_key=None)


def test_successful_synthesis_maps_request_and_response():
    p, client = provider(sdk_response("Hi"))
    result = p.synthesize(REQUEST)
    assert result.audio == b"\x00\x00" * 1600
    assert result.alignment.characters == ("H", "i")
    assert result.alignment.end_s == (0.1, 0.2)
    assert result.normalized_alignment is not None
    assert result.usage == {"request_id": "abc", "character_cost": "2"}
    call = client.calls[0]
    assert call["voice_id"] == "voice-123"
    assert call["text"] == "Hi"
    assert call["model_id"] == "eleven_multilingual_v2"
    assert call["output_format"] == "mp3_44100_128"
    assert call["request_options"] == {"max_retries": 0}  # SDK auto-retry disabled
    assert "voice_settings" not in call and "seed" not in call
    assert "previous_text" not in call and "next_text" not in call


def test_optional_parameters_are_forwarded():
    import dataclasses

    request = dataclasses.replace(
        REQUEST,
        settings={"stability": 0.4},
        seed=3,
        language_code="en",
        pronunciation_dictionaries=({"id": "d1", "version_id": "v1"},),
        previous_text="Before.",
        next_text="After.",
    )
    p, client = provider(sdk_response("Hi"))
    p.synthesize(request)
    call = client.calls[0]
    assert call["voice_settings"].stability == 0.4
    assert call["seed"] == 3
    assert call["language_code"] == "en"
    assert call["previous_text"] == "Before."
    assert call["next_text"] == "After."
    assert call["pronunciation_dictionary_locators"][0].pronunciation_dictionary_id == "d1"


def bad_alignment(**fields):
    good = {
        "characters": ["H", "i"],
        "character_start_times_seconds": [0.0, 0.1],
        "character_end_times_seconds": [0.1, 0.2],
    }
    good.update(fields)
    return SimpleNamespace(**good)


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (sdk_response(audio_base_64=""), "no audio"),
        (sdk_response(audio_base_64=None), "no audio"),
        (sdk_response(audio_base_64="!!not base64!!"), "not valid base64"),
        (sdk_response(alignment=None), "no alignment"),
        (sdk_response(alignment=bad_alignment(characters=[])), "empty"),
        (
            sdk_response(alignment=bad_alignment(character_end_times_seconds=[0.1])),
            "differ in length",
        ),
        (
            sdk_response(alignment=bad_alignment(character_start_times_seconds=[0.3, 0.1])),
            "ends before it starts",
        ),
        (
            sdk_response(
                alignment=bad_alignment(
                    character_start_times_seconds=[0.2, 0.1],
                    character_end_times_seconds=[0.3, 0.3],
                )
            ),
            "go backwards",
        ),
        (
            sdk_response(alignment=bad_alignment(character_start_times_seconds=[None, 0.1])),
            "not a number",
        ),
        (
            sdk_response(alignment=bad_alignment(character_end_times_seconds=[0.1, float("nan")])),
            "not finite",
        ),
        (sdk_response(alignment=bad_alignment(characters=None)), "missing characters"),
        (sdk_response(normalized_alignment=bad_alignment(characters=[])), "normalized alignment"),
    ],
)
def test_malformed_responses_are_rejected(response, expected):
    p, _ = provider(response)
    with pytest.raises(ProviderResponseError, match=expected):
        p.synthesize(REQUEST)


def test_missing_normalized_alignment_is_allowed():
    p, _ = provider(sdk_response(normalized_alignment=None))
    assert p.synthesize(REQUEST).normalized_alignment is None


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ProviderAuthError),
        (403, ProviderAuthError),
        (404, ProviderRequestError),
        (400, ProviderRequestError),
        (422, ProviderRequestError),
        (500, AmbiguousProviderError),
        (503, AmbiguousProviderError),
    ],
)
def test_api_errors_are_translated_and_not_retried(status, error):
    p, client = provider(ApiError(status_code=status, body={"detail": {"message": "nope"}}))
    with pytest.raises(error, match="nope"):
        p.synthesize(REQUEST)
    assert len(client.calls) == 1


def test_rate_limit_is_retried_once_then_succeeds():
    p, client = provider(ApiError(status_code=429, body={"detail": "slow down"}), sdk_response())
    assert p.synthesize(REQUEST).audio
    assert len(client.calls) == 2


def test_connection_failure_is_retried_up_to_the_limit():
    p, client = provider(httpx.ConnectError("refused"), httpx.ConnectError("refused"))
    with pytest.raises(ProviderError, match="after 2 attempts"):
        p.synthesize(REQUEST)
    assert len(client.calls) == 2


def test_read_timeout_is_ambiguous_and_never_retried():
    p, client = provider(httpx.ReadTimeout("slow"), sdk_response())
    with pytest.raises(AmbiguousProviderError, match="may have been processed and billed"):
        p.synthesize(REQUEST)
    assert len(client.calls) == 1


def test_error_messages_do_not_leak_the_api_key():
    client = FakeSDKClient(ApiError(status_code=401, body={"detail": "bad key"}))
    p = ElevenLabsProvider(api_key="sk-super-secret", client=client)
    with pytest.raises(ProviderAuthError) as excinfo:
        p.synthesize(REQUEST)
    assert "sk-super-secret" not in str(excinfo.value)


def test_unparseable_sdk_response_is_a_response_error():
    from elevenlabs.core.parse_error import ParsingError

    p, client = provider(ParsingError(status_code=200, body={"unexpected": True}))
    with pytest.raises(ProviderResponseError, match="could not parse"):
        p.synthesize(REQUEST)
    assert len(client.calls) == 1
