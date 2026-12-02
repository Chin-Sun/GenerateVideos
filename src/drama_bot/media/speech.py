"""Explicit unavailable capabilities; never synthesize placeholders in production.
Responsible for: declaring the speech and lip-sync capabilities as explicitly unavailable.
Not responsible for: synthesizing audio or moving lips; no real provider is configured.
Key exports: UnavailableSpeechProvider, UnavailableLipSyncProvider.
Design and failure semantics: both raise UnsupportedCapability instead of returning placeholder
audio, so a missing capability can never be mistaken for a passed quality check.
"""

from drama_bot.contracts import UnsupportedCapability


class UnavailableSpeechProvider:
    """SpeechProvider stand-in that always refuses."""
    def synthesize(self, line, destination):
        """Always raises UnsupportedCapability."""
        raise UnsupportedCapability("No real Chinese TTS provider configured")


class UnavailableLipSyncProvider:
    """LipSyncProvider stand-in that always refuses."""
    def synchronize(self, video, audio, destination):
        """Always raises UnsupportedCapability."""
        raise UnsupportedCapability("No real lip-sync provider configured; mouth motion unverified")
