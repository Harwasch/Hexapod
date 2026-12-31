"""Name the Pages branch a deploy.yml target may publish to, or stop.

Only `main` is the live website. A target that is not listed here must never reach it, so
there is no default. Prints the branch for `wrangler pages deploy --branch`.

Run:  python3 .github/scripts/pages_branch.py <target>
Test: python3 -m unittest discover -s .github/scripts
"""

from __future__ import annotations

import sys

BRANCHES = {
    "everything": "main",
    "web": "main",
    "globe": "globe",
    "new-design": "new-design",
}


def branch(target: str) -> str:
    if target not in BRANCHES:
        raise SystemExit(f"no Pages branch for target {target!r}; nothing was published")
    return BRANCHES[target]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: pages_branch.py <target>")
    print(branch(sys.argv[1]))
