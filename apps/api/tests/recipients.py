"""Static indicators. Dynamic destinations still require review when configuring a service."""

import os
import re
from pathlib import Path

LANGUAGES = {
    ".ts",
    ".tsx",
    ".py",
    ".js",
    ".jsx",
    ".mjs",
    ".swift",
    ".html",
    ".sh",
    ".kt",
    ".rs",
    ".go",
    ".cjs",
    ".css",
    ".mm",
    ".vue",
    ".java",
    ".dart",
}
EXCLUDED = {
    "tests",
    "test",
    "__tests__",
    "fixtures",
    "e2e",
    "node_modules",
    "dist",
    "build",
    "vendor",
    "DerivedData",
    "Pods",
    "coverage",
    "playwright-report",
    "test-results",
    "__pycache__",
}
SERVICES = (
    "r2.dev",
    "chatgpt.site",
    "pages.dev",
    "fly.dev",
    "neon.tech",
    "workers.dev",
    "r2.cloudflarestorage.com",
    "modal.run",
)


def destinations(source: str) -> set[str]:
    found = set()
    source = re.sub(r"(?m)^ATTRIBUTION_URL = .*", "", source)
    for host in re.findall(r"(?:https?|wss?)://([a-z0-9_.-]+\.[a-z]{2,})\b", source, re.I):
        host = host.lower()
        if host.endswith((".test", ".invalid", ".example", "example.com", "example.org")):
            continue
        found.add(next(("*." + d for d in SERVICES if host.endswith("." + d)), host))
    for name in re.findall(
        r"\b([A-Z]\w*(?:Client|SDK)|(?:Async)?(?:OpenAI|Anthropic)|OpenAI|Anthropic|Sentry|LiveKit|Stripe)\s*\(",
        source,
    ):
        found.add("sdk:" + name)
    for name in re.findall(r"\b(?:import|from)\s+[\"']?(@?[-a-zA-Z0-9_/]+)", source):
        if name.lower() in {
            "livekit",
            "livekit-client",
            "sentry_sdk",
            "modal",
            "boto3",
            "stripe",
            "smtplib",
            "openai",
            "anthropic",
            "aioboto3",
            "twilio",
            "googlemaps",
            "sendgrid",
        } or name.lower().endswith(("-sdk", "_sdk", "/sdk")):
            found.add("sdk:" + name)
    return found


def scan(root: Path) -> set[tuple[str, str]]:
    result = set()
    for area in ("apps", "tools"):
        for directory, dirs, files in os.walk(root / area):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in EXCLUDED]
            for name in files:
                path = Path(directory) / name
                if (
                    path.suffix not in LANGUAGES
                    or name.startswith((".", "test_"))
                    or re.search(r"\.(test|spec)\.", name)
                    or path.is_symlink()
                ):
                    continue
                for client in destinations(path.read_text(errors="replace")):
                    result.add((client, path.relative_to(root).as_posix()))
    return result
