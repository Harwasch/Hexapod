"""Preserve Xcode's incremental inputs across fresh Actions checkouts."""

import hashlib
import json
import os
from pathlib import Path

IOS = Path(__file__).resolve().parents[1]


def fingerprint(ios=IOS):
    # Hash before restoring DerivedData. Include generated GlobeWeb and fixtures.
    files = {}
    for tree in ('App', 'Modules', 'UITests', 'Fixtures'):
        for path in sorted((ios / tree).rglob('*')):
            if path.is_file() and not path.is_symlink():
                files[str(path.relative_to(ios))] = hashlib.sha256(path.read_bytes()).hexdigest()
    if not files:
        raise ValueError('No iOS inputs found')
    return files


def restore_times(ios, files):
    # Only consider files from this checkout, never paths supplied by the cache.
    snapshot = ios / 'build/input-times.json'
    old = json.loads(snapshot.read_text()) if snapshot.exists() else {}
    current = {}
    for name, digest in files.items():
        path = ios / name
        stat = path.stat()
        if name in old and old[name][0] == digest:
            os.utime(path, ns=(stat.st_atime_ns, old[name][1]))
        current[name] = [digest, path.stat().st_mtime_ns]
    snapshot.parent.mkdir(exist_ok=True)
    snapshot.write_text(json.dumps(current))


if __name__ == '__main__':
    import sys

    inputs = Path(os.environ['RUNNER_TEMP']) / 'ios-inputs.json'
    if sys.argv[1] == 'hash':
        inputs.write_text(json.dumps(fingerprint()))
        print(hashlib.sha256(inputs.read_bytes()).hexdigest())
    else:
        restore_times(IOS, json.loads(inputs.read_text()))
