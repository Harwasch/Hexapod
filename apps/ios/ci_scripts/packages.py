"""Build local packages or test Apple-only coverage with the iOS SDK, retaining all failures."""

import argparse
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time

IOS = Path(__file__).resolve().parents[1]


# Run 49183101461: consecutive package finish times put the three selected
# builds on each side at ~283 s vs ~265 s, including compilation and startup.
SHARDS = {
    1: ('ARAnswer', 'DroneExplore', 'DroneKit', 'Globe', 'LiveLink', 'LiveSplat',
        'Perception', 'PhoneTrain', 'Upload'),
    2: ('Capture', 'Cloud', 'DroneMission', 'DroneTrack', 'EntitySchema', 'Networking',
        'Router', 'Voice', 'App'),
}

PORTABLE = {'Foundation', 'FoundationNetworking', 'Testing', 'XCTest', 'AppSupport', 'PhoneTrainPrep',
            # Additional drone targets and the host library in the Linux tests.
            'DroneSimulated', 'CTracking', 'Glibc',
            # Part of the Swift toolchain, on Linux too.
            'Synchronization'}


def simulator_tests(path, portable):
    """Check markers and count one declaration per parameterized test."""
    guards = []
    needs_marker = False
    marked = False
    count = 0
    for number, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.split('//', 1)[0].strip()
        if line.startswith(('#else', '#endif')):
            guards.pop()
        if line.startswith(('#if', '#else')):
            guards.append(line.replace(' ', ''))
        imports = re.findall(r'\bimport\s+(\w+)', line)
        if any(module not in portable for module in imports):
            needs_marker = True
        apple = any(
            re.search(r'(?<!!)os\(iOS\)|!os\(Linux\)|targetEnvironment\(simulator\)', guard)
            or any(module not in portable for module in re.findall(r'canImport\((\w+)\)', guard))
            for guard in guards
        )
        device = any('!targetEnvironment(simulator)' in guard for guard in guards)
        if apple and not device:
            needs_marker = True
        if apple and 'XCTestCase' in line:
            raise ValueError(f'{path}:{number}: use Swift Testing with .appleOnly for Apple coverage')
        if not re.search(r'@Test\b', line):
            continue
        tagged = '.tags(.appleOnly)' in line
        if apple and not tagged:
            raise ValueError(f'{path}:{number}: mark the guarded test @Test(.tags(.appleOnly))')
        if tagged and not apple:
            raise ValueError(f'{path}:{number}: .appleOnly requires an Apple platform guard')
        if tagged:
            marked = True
            if not device and '.disabled(' not in line:
                count += 1
    if needs_marker and not marked:
        raise ValueError(f'{path}: Apple import or guard requires an .appleOnly test')
    return count


def apple_inventory(ios):
    paths = manifests(ios)
    portable = PORTABLE | {path.parent.name for path in paths}
    return {
        path.parent.name: sum(simulator_tests(file, portable)
                              for file in (path.parent / 'Tests').rglob('*.swift'))
        for path in paths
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


def run_packages(mode, ios=IOS, destination=None, shard=None, full=False):
    selected = manifests(ios, shard)
    apple_only = mode == 'test' and not full
    if apple_only:
        inventory = apple_inventory(ios)
        selected = [path for path in selected if inventory[path.parent.name]]
        if not selected:
            raise ValueError('No Apple-only simulator tests selected')
    logs = ios / 'build' / ('package-logs' if mode == 'build' else 'test-logs')
    logs.mkdir(parents=True, exist_ok=True)
    rows = ['| Package | Result | Action | Elapsed |', '| --- | --- | --- | --- |']
    failed = False
    for manifest in selected:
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
                if apple_only:
                    if action != 'test':
                        raise ValueError('Tagged tests require a test target')
                    command.extend(['-only-testing-tags', 'appleOnly'])
                    if manifest.parent.name == 'App':
                        # XCTest has no Swift Testing tags.
                        command.append('-skip-testing:AppSupportTests/ScanPerformanceTests')
                log.write(f'Command: {command!r}\n')
                log.flush()
                status = subprocess.run(command, cwd=manifest.parent, stdout=log, stderr=subprocess.STDOUT).returncode
                if apple_only and status == 0:
                    # Xcode can report success even when a filter matches nothing.
                    log.flush()
                    output = log_path.read_text(errors='replace')
                    counts = re.findall(r'Test run with (\d+) tests?\b', output)
                    expected = inventory[manifest.parent.name]
                    if counts != [str(expected)]:
                        raise ValueError(f'Expected {expected} appleOnly tests, saw {counts}')
                    if re.search(r'Executed [1-9]\d* tests?, with', output):
                        raise ValueError('Unexpected XCTest execution in Apple-only run')
                    action = f'test ({expected} Apple-only)'
            except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
                log.write(f'{error}\n')
                status = 1
        elapsed = time.monotonic() - started
        # The full log is an artifact. Show what a run measured, and why it failed, here.
        for line in log_path.read_text(errors='replace').splitlines():
            if 'MEASURED ' in line or (status and re.search(r'\berror: |✘', line)):
                print(line[:400], flush=True)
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
    parser.add_argument('mode', choices=('build', 'test', 'check'))
    parser.add_argument('--shard', type=int, choices=SHARDS)
    parser.add_argument('--full', action='store_true', help='Test every package without tag filters')
    args = parser.parse_args()
    if args.mode == 'check':
        print('Apple-only simulator tests:', apple_inventory(IOS))
        return 0
    destination = None
    if args.mode == 'test':
        result = subprocess.run(
            ['xcrun', 'simctl', 'list', 'devices', 'available', '--json'],
            capture_output=True, text=True, check=True,
        )
        destination = simulator_destination(json.loads(result.stdout)['devices'])
        print(f'Test destination: {destination}', flush=True)
    return run_packages(args.mode, destination=destination, shard=args.shard, full=args.full)


if __name__ == '__main__':
    sys.exit(main())
