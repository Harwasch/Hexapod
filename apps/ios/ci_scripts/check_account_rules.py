"""Check each iPhone rule in an isolated copy. Run under the shared batch limit."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

IOS = Path(__file__).resolve().parents[1]
INVENTORY = IOS / "ci_scripts/account_rules.jsonl"


def mutate(rule, source):
    old, n = rule["old"], rule["nth"]
    parts = source.split(old)
    if len(parts) <= n:
        raise ValueError(rule["id"])
    return old.join(parts[:n]) + rule["new"] + old.join(parts[n:])


def main():
    root = Path(os.environ["PIECE"]) / "removals"
    copy = root / "ios"
    root.mkdir(parents=True, exist_ok=True)
    if copy.exists():
        shutil.rmtree(copy)
    shutil.copytree(
        IOS, copy, ignore=shutil.ignore_patterns(".build", "__pycache__", ".swiftpm")
    )
    rules = [json.loads(line) for line in INVENTORY.read_text().splitlines()]
    if sys.argv[1:]:
        wanted = set(sys.argv[1:])
        rules = [rule for rule in rules if rule["id"] in wanted]
        if len(rules) != len(wanted):
            raise SystemExit("Unknown rule")
    swift = [
        "swift",
        "test",
        "-Xswiftc",
        "-use-ld=lld",
        "--package-path",
        "App",
        "--jobs",
        "2",
        "--disable-sandbox",
        "--no-parallel",
        "--scratch-path",
        str(root / "build"),
        "--filter",
    ]
    python = [sys.executable, "-m", "unittest"]
    suites = (
        (
            "swift",
            swift + ["Account(Access|Portal|Upload|Review|Homes|Transition)Tests"],
        ),
        ("python", python + ["ci_scripts.test_privacy_manifest", "-v"]),
    )

    def run(label, command):
        log = root / (label + ".log")
        with log.open("w") as out:
            result = subprocess.run(
                command,
                check=False,
                cwd=copy,
                stdout=out,
                stderr=subprocess.STDOUT,
                timeout=900,
            )
        return result.returncode, log.read_text()

    for kind, command in suites:
        status, output = run("baseline-" + kind, command)
        if status:
            raise SystemExit("Baseline failed in " + kind)
        for rule in rules:
            name = rule["test"]
            if name.startswith("test_") == (kind == "python") and name not in output:
                raise SystemExit("Missing baseline " + name)

    failures = 0
    with (root / "results.tsv").open("w") as table:
        for rule in rules:
            path = copy / rule["path"]
            original = path.read_text()
            name = rule["test"]
            is_python = name.startswith("test_")
            try:
                path.write_text(mutate(rule, original))
                command = (
                    python + ["ci_scripts.test_privacy_manifest.ManifestTests." + name]
                    if is_python
                    else swift + [name]
                )
                status, output = run(rule["id"], command)
                expected = (
                    "FAIL: " + name
                    if is_python
                    else r"Test " + name + r"\(\) (?:recorded an issue|failed)"
                )
                caught = status == 1 and re.search(expected, output)
                outcome = "caught" if caught else "survived" if status == 0 else "error"
                if not caught:
                    failures += 1
                line = "\t".join([rule["id"], outcome, name, rule["rule"]])
                print(line, file=table, flush=True)
                print(line, flush=True)
            finally:
                path.write_text(original)
    raise SystemExit(bool(failures))


if __name__ == "__main__":
    main()
