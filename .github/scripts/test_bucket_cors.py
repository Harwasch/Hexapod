"""Adding the globe site to the buckets' CORS rules (.github/scripts/bucket_cors.py)."""

from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

import bucket_cors  # noqa: E402

MAIN, GLOBE = "https://app.example", "https://globe.app.example"
RULE = {
    "ID": "browser-multipart-upload",
    "AllowedOrigins": [MAIN],
    "AllowedMethods": ["PUT"],
    "ExposeHeaders": ["ETag"],
}


class BucketCorsTests(unittest.TestCase):
    def test_only_the_origins_change(self) -> None:
        other = {**RULE, "ID": "someone-else", "AllowedOrigins": ["https://other.example"]}
        self.assertEqual(
            bucket_cors.allow([RULE, other], MAIN, GLOBE),
            [{**RULE, "AllowedOrigins": [MAIN, GLOBE]}, other],
        )
        self.assertEqual(RULE["AllowedOrigins"], [MAIN])

    def test_a_document_that_does_not_serve_the_site_is_left_alone(self) -> None:
        with self.assertRaises(SystemExit):
            bucket_cors.allow([{**RULE, "AllowedOrigins": ["https://other.example"]}], MAIN, GLOBE)

    def test_a_second_run_writes_nothing_and_names_no_bucket(self) -> None:
        live, writes = {"CORSRules": [RULE]}, []

        def s3api(command: str, bucket: str, *args: str) -> str:
            if command == "put-bucket-cors":
                writes.append(bucket)
                live.update(json.loads(args[1]))
            return json.dumps(live)

        out = io.StringIO()
        with mock.patch.object(bucket_cors, "s3api", s3api), redirect_stdout(out):
            bucket_cors.main([MAIN, GLOBE, "secret-bucket"])
            bucket_cors.main([MAIN, GLOBE, "secret-bucket"])
        self.assertEqual(writes, ["secret-bucket"])
        self.assertIn("already allowed", out.getvalue())
        self.assertNotIn("secret-bucket", out.getvalue())


if __name__ == "__main__":
    unittest.main()
