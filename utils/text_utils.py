"""
Text processing utilities shared across the bridge agent and TTS/STT providers.
"""
import re


def normalize_words(text: str) -> list[str]:
    """Lowercase and strip punctuation to get a comparable word list."""
    return re.sub(r"[^\w\s]", "", text.lower()).split()
