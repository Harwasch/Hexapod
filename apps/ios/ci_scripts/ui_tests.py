"""Run app UI tests on the same available simulator policy as the package gate."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from packages import IOS, simulator_destination


SMOKE_TESTS = ('testRecordUploadAndOpenCapture', 'testReviewBoards', 'testScanWarnings', 'testPlaceStates', 'testExpert', 'testSettingsLiveSplatToggle', 'testSimulatedFlight')


def ui_command(destination, ios=IOS, products=None):
    full = os.environ.get('FULL_UI_TESTS', 'false').lower() == 'true'
    filters = [] if full else [f'-only-testing:HexUITests/HexUITests/{test}' for test in SMOKE_TESTS]
    if products is not None:
        runs = list(products.resolve().glob('*.xctestrun'))
        if len(runs) != 1 or not runs[0].is_file():
            raise ValueError(f'Expected one .xctestrun in {products}, found {runs}')
        action = ['test-without-building', '-xctestrun', str(runs[0])]
    else:
        # Local runs still build from the generated project.
        action = [
            'test', '-project', 'Hex.xcodeproj', '-scheme', 'HexUITests',
            '-configuration', 'Debug', '-derivedDataPath', str(ios / 'build/UI-DerivedData'),
            '-jobs', '4', '-skipMacroValidation', 'CODE_SIGNING_ALLOWED=NO',
            'HEX_API_BASE_URL=' + os.environ.get('HEX_API_BASE_URL', 'https://twin-api.fly.dev'),
            'HEX_WEB_BASE_URL=' + os.environ.get('HEX_WEB_BASE_URL', 'https://twin-web-f57.pages.dev'),
        ]
    return [
        'xcodebuild', *action, '-destination', destination,
        '-resultBundlePath', str(ios / 'build/HexUITests.xcresult'),
        # testRecordUploadAndOpenCapture took 230 s on 98b22d6 and 316-394 s with the 2026-12-26
        # upload/UI changes on the same runners, so 300 s cut it off at its last steps.
        '-test-timeouts-enabled', 'YES', '-default-test-execution-time-allowance', '600',
        '-maximum-test-execution-time-allowance', '600',
        '-parallel-testing-enabled', 'NO', *filters,
    ]


def boot_simulator(destination):
    identifier = destination.split('id=', 1)[1]
    # simctl boot reports an error for an already booted device. Check state so a
    # real boot failure still fails the job, then wait for services to be ready.
    state = subprocess.run(
        ['xcrun', 'simctl', 'list', 'devices', 'booted', '--json'],
        capture_output=True, text=True, check=True,
    )
    booted = {d['udid'] for group in json.loads(state.stdout)['devices'].values() for d in group}
    if identifier not in booted:
        subprocess.run(['xcrun', 'simctl', 'boot', identifier], check=True)
    subprocess.run(['xcrun', 'simctl', 'bootstatus', identifier, '-b'], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--products', type=Path, help='Run the .xctestrun in a restored Build/Products directory')
    boot = parser.add_mutually_exclusive_group()
    boot.add_argument('--boot-only', type=Path, metavar='FILE', help='Write the destination once ready and exit')
    boot.add_argument('--booted', help='Reuse a destination already checked by --boot-only')
    args = parser.parse_args()
    destination = args.booted
    if destination is None:
        start = time.monotonic()
        devices = subprocess.run(
            ['xcrun', 'simctl', 'list', 'devices', 'available', '--json'],
            capture_output=True, text=True, check=True,
        )
        destination = simulator_destination(json.loads(devices.stdout)['devices'])
        boot_simulator(destination)
        print(f'Simulator ready after {time.monotonic() - start:.1f}s: {destination}', flush=True)
        if args.boot_only:
            args.boot_only.write_text(destination)
            return 0
    command = ui_command(destination, products=args.products)
    result = IOS / 'build/HexUITests.xcresult'
    if result.exists():
        shutil.rmtree(result)
    result.parent.mkdir(parents=True, exist_ok=True)
    print(f'UI test destination: {destination}', flush=True)
    print('Selected UI tests:', [arg for arg in command if arg.startswith('-only-testing:')] or 'all',
          flush=True)
    with (IOS / 'build/ui-tests.log').open('w') as log:
        status = subprocess.run(command, cwd=IOS, stdout=log, stderr=subprocess.STDOUT).returncode
    print((IOS / 'build/ui-tests.log').read_text()[-12000:])
    return status


if __name__ == '__main__':
    sys.exit(main())
