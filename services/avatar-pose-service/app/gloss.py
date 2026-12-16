"""Natural text -> sign-gloss tokens (``POST /v1/gloss``).

English SVO syntax does not map 1:1 onto ASL/BSL topic-comment and spatial
grammar. This module converts a transcript into the gloss sequence the avatar
retargeter expects, using the same closed vocabulary as generation/recognition
(ADR-0002) and fingerspelling for anything left over.

⚠️  Deterministic placeholder. The vocabulary's glosses are *unverified*
engineering values pending the Deaf-community/linguist consultation required by
ADR-0002. The small content-word map below exists to make the pipeline testable,
not to claim linguistic correctness.
"""

from __future__ import annotations

import re

from inclusaai_contracts.api import GlossResponse, SignLanguage
from inclusaai_sign_vocab import PHRASES, match
from inclusaai_sign_vocab import normalize as vocab_normalize

_WORD_RE = re.compile(r"[a-z0-9]+")

# Function words carry little meaning in a gloss stream and are dropped.
_STOP_WORDS = frozenset(
    {"a", "an", "the", "am", "is", "are", "was", "were", "to", "of", "in", "at", "for",
     "and", "or", "that", "this", "it", "on", "with", "by", "from", "as"}
)

# A few high-frequency content words -> plausible glosses (placeholder).
_CONTENT_GLOSS = {
    "i": "ME",
    "me": "ME",
    "my": "ME",
    "you": "YOU",
    "your": "YOU",
    "we": "WE",
    "our": "WE",
    "go": "GO",
    "going": "GO",
    "went": "GO",
    "come": "COME",
    "store": "STORE",
    "see": "SEE",
    "want": "WANT",
    "need": "WANT",
    "like": "LIKE",
    "have": "HAVE",
    "has": "HAVE",
    "do": "DO",
    "does": "DO",
    "not": "NOT",
    "here": "HERE",
    "there": "THERE",
    "today": "TODAY",
    "now": "NOW",
}

_MAX_SURFACE = max(
    len(vocab_normalize(surface).split())
    for phrase in PHRASES
    for surface in (phrase.english, *phrase.aliases)
)


def to_gloss(text: str, sign_language: SignLanguage = "asl") -> GlossResponse:
    """Convert ``text`` to gloss tokens for the requested (placeholder) sign language.

    Longest closed-vocabulary phrases win; leftover tokens are mapped through a
    small content-word table, dropped if they are function words, or fingerspelled
    letter-by-letter as a last resort.
    """
    tokens = _WORD_RE.findall(text.lower())
    gloss: list[str] = []
    i = 0
    while i < len(tokens):
        matched = False
        for span in range(min(_MAX_SURFACE, len(tokens) - i), 0, -1):
            phrase = match(" ".join(tokens[i : i + span]))
            if phrase is None:
                continue
            gloss.extend(phrase.gloss.split())
            i += span
            matched = True
            break
        if matched:
            continue

        token = tokens[i]
        i += 1
        if token in _STOP_WORDS:
            continue
        if token in _CONTENT_GLOSS:
            gloss.append(_CONTENT_GLOSS[token])
            continue
        # Digits are covered by the closed number phrases; spell other words.
        gloss.extend(ch.upper() for ch in token if ch.isalpha())

    return GlossResponse(
        gloss_tokens=gloss,
        expressions=["neutral"],
    )
