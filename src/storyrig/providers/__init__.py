"""Speech synthesis providers."""

from storyrig.providers.base import (
    AmbiguousProviderError,
    CharacterAlignment,
    Provider,
    ProviderAuthError,
    ProviderError,
    ProviderRequestError,
    ProviderResponseError,
    SynthesisRequest,
    SynthesisResult,
)

__all__ = [
    "AmbiguousProviderError",
    "CharacterAlignment",
    "Provider",
    "ProviderAuthError",
    "ProviderError",
    "ProviderRequestError",
    "ProviderResponseError",
    "SynthesisRequest",
    "SynthesisResult",
]
