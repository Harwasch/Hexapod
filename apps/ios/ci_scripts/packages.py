"""Build/test every local package with the iOS SDK, retaining all failures."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

IOS = Path(__file__).resolve().parents[1]


# Run 49183101461: 67.734 s of tests in 18 min of serial package invocations.
# LiveSplat alone took 50.900 s. Give it one fewer build and put the wide
# AppSupport graph and the next longest tests (ARAnswer, Perception) opposite.
SHARDS = {
    1: ('Capture', 'Globe', 'LiveSplat', 'PhoneTrain', 'Router', 'Upload'),  # 52.075 s
    2: ('ARAnswer', 'Cloud', 'EntitySchema', 'Networking', 'Perception', 'Voice', 'App'),  # 15.659 s
}


def manifests(ios, shard=None):
    paths = sorted((ios / 'Modules').glob('*/Package.swift')) + [ios / 'App/Package.swift']
    if shard is None:
        return paths
    assigned = [name for group in SHARDS.values() for name in group]
    if sorted(assigned) != sorted(path.parent.name for path in paths):
        raise ValueError('Assign each module and App exactly once in packages.py SHARDS')
    return [path for path in paths if path.parent.name in SHARDS[shard]]


def simulator_destination(devices):
    """Prefer iPhone 17 Pro, otherwise the newest available iPhone/runtime."""
    candidates = []
    for runtime, entries in devices.items():
        if '.iOS-' not in runtime:
            continue
        version = tuple(int(part) for part in runtime.split('.iOS-')[1].split('-'))
        for device in entries:
            name = device['name']
            if device.get('isAvailable') and name.startswith('iPhone'):
                # Model number first, with Pro before the base model on fallback.
                model = int(name.split()[1]) if name.split()[1].isdigit() else 0
                candidates.append(((name == 'iPhone 17 Pro', version, model, 'Pro' in name, name), device['udid']))
    if not candidates:
        raise RuntimeError('No available iPhone simulator; install an iOS simulator runtime.')
    return f'platform=iOS Simulator,id={max(candidates)[1]}'


def run_packages(mode, ios=IOS, destination=None, shard=None):
    logs = ios / 'build' / ('package-logs' if mode == 'build' else 'test-logs')
    logs.mkdir(parents=True, exist_ok=True)
    rows = ['| Package | Result | Action | Elapsed |', '| --- | --- | --- | --- |']
    failed = False
    for manifest in manifests(ios, shard):
        started = time.monotonic()
        label = str(manifest.parent.relative_to(ios))
        log_path = logs / f'{manifest.parent.name}.log'
        action = 'dump-package'
        with log_path.open('w') as log:
            try:
                result = subprocess.run(
                    ['swift', 'package', 'dump-package'], cwd=manifest.parent,
                    stdout=subprocess.PIPE, stderr=log, text=True, check=True,
                )
                package = json.loads(result.stdout)
                # xcodebuild test builds the scheme. Keep standalone simulator
                # builds for packages that have no test action.
                action = 'test' if mode == 'test' and any(t['type'] == 'test' for t in package['targets']) else 'build'
                # Xcode names a package's scheme after the package only when it has a
                # single product; with several it is `<name>-Package`, and only that
                # one carries the test action (PhoneTrain: PhoneTrainPrep + PhoneTrain).
                multiple = len(package.get('products', [])) > 1
                scheme = f"{package['name']}-Package" if multiple else package['name']
                command = [
                    'xcodebuild', action, '-scheme', scheme,
                    '-destination', destination if action == 'test' else 'generic/platform=iOS Simulator',
                    '-derivedDataPath', str(manifest.parent / '.build' / 'DerivedData'),
                    '-jobs', '4', '-skipMacroValidation', 'CODE_SIGNING_ALLOWED=NO',
                ]
                log.write(f'Command: {command!r}\n')
                log.flush()
                status = subprocess.run(command, cwd=manifest.parent, stdout=log, stderr=subprocess.STDOUT).returncode
            except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
                log.write(f'{error}\n')
                status = 1
        elapsed = time.monotonic() - started
        rows.append(f'| {label} | {"PASS" if status == 0 else "FAIL"} | {action} | {elapsed:.1f} s |')
        failed = failed or status != 0
    summary = '\n'.join(rows) + '\n'
    print(summary, flush=True)
    (logs / 'summary.md').write_text(summary)
    if os.environ.get('GITHUB_STEP_SUMMARY'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
            output.write(summary)
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('build', 'test'))
    parser.add_argument('--shard', type=int, choices=SHARDS)
    args = parser.parse_args()
    destination = None
    if args.mode == 'test':
        result = subprocess.run(
            ['xcrun', 'simctl', 'list', 'devices', 'available', '--json'],
            capture_output=True, text=True, check=True,
        )
        destination = simulator_destination(json.loads(result.stdout)['devices'])
        print(f'Test destination: {destination}', flush=True)
    return run_packages(args.mode, destination=destination, shard=args.shard)


if __name__ == '__main__':
    sys.exit(main())
