"""Preflight the stage allowance. Only the API prices and commits charges."""

from dataclasses import dataclass

OPUS = "claude-opus-5-6"
ASTRA = "gpt-6.3-astra"
PROVIDERS = {OPUS: "anthropic", ASTRA: "openai"}
LIMIT = 90 * 60
CORES = 2
GIB = 8


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0

    def units(self) -> dict[str, int]:
        counts = {
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "cacheWriteTokens": self.cache_creation_input_tokens,
            "cacheReadTokens": self.cache_read_input_tokens,
        }
        if any(type(n) is not int or n < 0 for n in counts.values()):
            raise ValueError("Invalid usage")
        return counts


def worst_case(model: str, counted: int, max_tokens: int) -> Usage:
    # Every Opus token could miss the cache. Astra uses no cache breakpoints.
    if model == OPUS:
        return Usage(0, max_tokens, cache_creation_input_tokens=counted)
    if model == ASTRA:
        return Usage(counted, max_tokens)
    raise ValueError("Unknown model")


def machine_units(seconds: int) -> dict[str, int]:
    return {"coreSeconds": CORES * seconds, "gibSeconds": GIB * seconds}


# Standard tier, 2026-12-28. Mirror only the worst-case rates from agent_money.
# https://platform.claude.com/docs/en/models/opus-5-6/overview
# https://developers.openai.com/api/docs/models/gpt-6.3-astra
def output_limit(model: str, count: int, available: int) -> int:
    if model == OPUS:
        full, prompt, output = 32_000, 5, 20
    elif model == ASTRA:
        full = 16_000
        prompt, output = (16, 60) if count > 272_000 else (8, 40)
    else:
        raise ValueError("Unknown model")
    for limit in (full, 8000):
        if prompt * count + output * limit <= available:
            return limit
    return 0
