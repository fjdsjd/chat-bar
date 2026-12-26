"""Bounds for V2 Pro's Japanese semantic decoder (25 frames per second)."""
import re


def speech_floor(language, phones, text, *, streaming=False, dense=False):
    # Reference recordings are typically ~3 frames/phone. Use a conservative
    # lower bound and do not stretch audio or pad short interjections.
    if language != "ja":
        return 5
    cap = 72
    if streaming and not dense:
        # No extra startup latency without a pause. A single internal
        # comma or ellipsis can otherwise turn a laugh into the entire line.
        cap = 48 if re.search(r"\w[、，,…〜～。！？!?]+\s*\w", text) else 24
    return max(5, min(cap, int(1.7 * phones)))
