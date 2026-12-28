"""Usage units only. The API owns the price table and both caps."""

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
