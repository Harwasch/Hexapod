"""Let one more website read and upload to the R2 buckets, changing nothing else.

`put-bucket-cors` replaces a bucket's whole document, so this reads the live one and adds
the origin to each rule that already serves the main website. Run again, it changes nothing.
Run by deploy.yml's `globe` target. The log is public: it prints rule counts, never a bucket.

Run:  python3 .github/scripts/bucket_cors.py <main origin> <new origin> <bucket>...
      (CLOUDFLARE_ACCOUNT_ID, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY)
Test: python3 -m unittest discover -s .github/scripts
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys


def allow(rules: list[dict], main: str, new: str) -> list[dict]:
    """The rules with `new` beside `main`; refuses a document that does not serve `main`."""
    out = copy.deepcopy(rules)
    serving = [rule for rule in out if {main, "*"} & set(rule["AllowedOrigins"])]
    if not serving:
        raise SystemExit("no rule serves the main website; not touching this bucket")
    for rule in serving:
        if not {new, "*"} & set(rule["AllowedOrigins"]):
            rule["AllowedOrigins"].append(new)
    return out


def s3api(command: str, bucket: str, *args: str) -> str:
    endpoint = f"https://{os.environ['CLOUDFLARE_ACCOUNT_ID']}.r2.cloudflarestorage.com"
    done = subprocess.run(
        ["aws", "s3api", command, "--endpoint-url", endpoint, "--region", "auto"]
        + ["--bucket", bucket, "--output", "json", *args],
        capture_output=True,
        text=True,
    )
    if done.returncode:
        raise SystemExit(f"{command} failed (exit {done.returncode}); output withheld")
    return done.stdout


def main(argv: list[str]) -> None:
    site, new, *buckets = argv
    for number, bucket in enumerate(buckets, 1):
        before = json.loads(s3api("get-bucket-cors", bucket))["CORSRules"]
        after = allow(before, site, new)
        if after == before:
            print(f"bucket {number}: already allowed ({len(before)} rules)")
            continue
        document = json.dumps({"CORSRules": after})
        s3api("put-bucket-cors", bucket, "--cors-configuration", document)
        if json.loads(s3api("get-bucket-cors", bucket))["CORSRules"] != after:
            raise SystemExit(f"bucket {number}: the rules read back differ from those written")
        print(f"bucket {number}: added to {len(after)} rules")


if __name__ == "__main__":
    main(sys.argv[1:])
