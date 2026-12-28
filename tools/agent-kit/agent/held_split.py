"""Which keyframes are held out for judging. API and runner ship identical copies.

A frame is held out when the SHA-256 of its *stored* keyframe bytes (the
`scene_previews` row, before any read-time correction) starts with a byte divisible
by 4: a quarter of the frames, the same on every machine, and the same frame on the
same side wherever it is copied byte for byte. The API hashes the row in Postgres and
sends the hex digest with every full preview as `HEADER`; the runner splits on that
header, never on bytes it decoded, so the two can never disagree and a frame the runner
holds out was never served to a customer's agent as a training frame.
"""

import hashlib

HEADER = "X-Keyframe-SHA256"


def digest(stored: bytes) -> bytes:
    return hashlib.sha256(stored).digest()


def held(stored_digest: bytes) -> bool:
    return stored_digest[0] % 4 == 0
