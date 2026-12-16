"""Exercise collection and simulator selection without Apple tools or a network."""

import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import yaml

import packages


class PackageRunnerTests(unittest.TestCase):
    def test_matrix_runs_every_real_manifest_once_with_independent_logs(self):
        root = packages.IOS.parents[1]
        jobs = yaml.safe_load((root / '.github/workflows/ios.yml').read_text())['jobs']
        tests = jobs['tests']
        self.assertIs(tests['strategy']['fail-fast'], False)
        shards = tests['strategy']['matrix']['shard']
        self.assertCountEqual(shards, [1, 2])
        self.assertCountEqual(shards, packages.SHARDS)
        self.assertNotIn('continue-on-error', tests)
        runner = next(step for step in tests['steps'] if 'packages.py' in step.get('run', ''))
        self.assertIn('packages.py test --shard ${{ matrix.shard }}', runner['run'])
        self.assertNotIn('continue-on-error', runner)
        upload = next(step for step in tests['steps'] if step.get('uses') == 'actions/upload-artifact@v4')
        self.assertEqual(upload['if'], '${{ always() }}')
        self.assertEqual(upload['with']['name'], 'ios-test-logs-${{ matrix.shard }}')
        self.assertEqual(upload['with']['path'], 'apps/ios/build/test-logs')
        expected = list(packages.IOS.glob('Modules/*/Package.swift')) + [packages.IOS / 'App/Package.swift']
        actual = [path for shard in shards for path in packages.manifests(packages.IOS, shard)]
        self.assertCountEqual(actual, expected)

    def test_apple_inventory_counts_functions_once_and_omits_host_and_device_cases(self):
        counts = packages.apple_inventory(packages.IOS)
        self.assertEqual({name: n for name, n in counts.items() if n}, {
            'ARAnswer': 3, 'Capture': 1, 'LiveSplat': 18, 'Networking': 1, 'Perception': 2, 'Voice': 1, 'App': 2,
        })
        self.assertEqual([sum(counts[name] for name in group) for group in packages.SHARDS.values()], [23, 5])

    def test_new_apple_imports_and_untagged_guarded_siblings_fail_the_check(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'FeatureTests.swift'
            for code in [
                '@preconcurrency import Metal', 'import UIKit', 'import NewFramework',
                '@Test(.tags(.appleOnly)) func portable() {}',
                '#if os(iOS)\n@Test func newTest() {}\n#endif',
                '#if canImport(ARKit)\n@Test(.tags(.appleOnly)) func old() {}\n@Test func new() {}\n#endif',
                '#if canImport(RealityKit)\nfinal class Scene: XCTestCase { }\n#endif',
            ]:
                path.write_text(code)
                with self.subTest(code=code), self.assertRaisesRegex(ValueError, 'appleOnly'):
                    packages.simulator_tests(path, packages.PORTABLE)
            path.write_text('#if canImport(FoundationNetworking)\nimport FoundationNetworking\n#endif\n'
                            '#if !os(iOS)\n@Test func linux() {}\n#endif')
            self.assertEqual(packages.simulator_tests(path, packages.PORTABLE), 0)

    def test_default_skips_portable_manifests_and_rejects_silent_filter_misses(self):
        with tempfile.TemporaryDirectory() as directory:
            ios = Path(directory)
            for name in ('Modules/Native', 'Modules/Extra', 'Modules/Portable', 'App'):
                target = ios / name / 'Tests'
                target.mkdir(parents=True)
                (target.parent / 'Package.swift').touch()
                code = '@Test func shared() {}'
                if name != 'Modules/Portable':
                    code += '\n#if os(iOS)\n@Test(.tags(.appleOnly)) func apple() {}\n#endif'
                (target / 'Tests.swift').write_text(code)

            calls = []

            def run(command, **kwargs):
                parent = kwargs['cwd'].name
                self.assertNotEqual(parent, 'Portable')
                if command[0] == 'swift':
                    data = {'name': parent, 'targets': [{'type': 'test'}]}
                    return subprocess.CompletedProcess(command, 0, json.dumps(data))
                calls.append(command)
                if parent == 'Extra':
                    kwargs['stdout'].write('Executed 3 tests, with 0 failures\n')
                if parent != 'Native':
                    kwargs['stdout'].write('✔ Test run with 1 test in 0 suites passed after 1 second.\n')
                return subprocess.CompletedProcess(command, 0)

            with patch.object(packages.subprocess, 'run', side_effect=run), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(packages.run_packages('test', ios, 'fixture'), 1)
            self.assertEqual(len(calls), 3)
            for command in calls:
                self.assertEqual(command[command.index('-only-testing-tags') + 1], 'appleOnly')
            self.assertIn('-skip-testing:AppSupportTests/ScanPerformanceTests', calls[-1])
            summary = (ios / 'build/test-logs/summary.md').read_text()
            self.assertIn('Modules/Native | FAIL', summary)
            self.assertIn('Modules/Extra | FAIL', summary)
            self.assertIn('App | PASS | test (1 Apple-only)', summary)

    def test_shards_reject_missing_or_duplicate_assignments_before_building(self):
        for names in [(), ('App', 'App')]:
            with patch.dict(packages.SHARDS, {1: names}):
                with self.assertRaisesRegex(ValueError, 'exactly once'):
                    packages.manifests(packages.IOS, 2)

    def test_build_collects_failures_and_still_builds_app_support(self):
        with tempfile.TemporaryDirectory() as directory:
            ios = Path(directory)
            for name in ('Modules/First', 'Modules/Second', 'App'):
                path = ios / name / 'Package.swift'
                path.parent.mkdir(parents=True)
                path.touch()
            calls = []

            def run(command, **kwargs):
                parent = kwargs['cwd'].name
                if command[0] == 'swift':
                    return subprocess.CompletedProcess(command, 0, json.dumps({
                        'name': 'AppSupport' if parent == 'App' else parent,
                        'targets': [{'type': 'test'}],
                    }))
                calls.append(command)
                kwargs['stdout'].write(f'raw log for {parent}\n')
                return subprocess.CompletedProcess(command, int(parent == 'First'))

            summary = ios / 'step-summary'
            with patch.object(packages.subprocess, 'run', side_effect=run), patch.dict(
                packages.os.environ, {'GITHUB_STEP_SUMMARY': str(summary)}
            ), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(packages.run_packages('build', ios), 1)
            self.assertEqual([c[c.index('-scheme') + 1] for c in calls], ['First', 'Second', 'AppSupport'])
            for command in calls:
                self.assertIn('generic/platform=iOS Simulator', command)
                self.assertIn('-skipMacroValidation', command)
                self.assertIn('CODE_SIGNING_ALLOWED=NO', command)
            self.assertIn('| Modules/First | FAIL |', summary.read_text())
            self.assertIn('| App | PASS |', summary.read_text())
            self.assertEqual(len(list((ios / 'build/package-logs').glob('*.log'))), 3)

    def test_multi_product_package_uses_the_package_scheme(self):
        with tempfile.TemporaryDirectory() as directory:
            ios = Path(directory)
            for name in ('Modules/Single', 'Modules/Multi', 'App'):
                path = ios / name / 'Package.swift'
                path.parent.mkdir(parents=True)
                path.touch()
            calls = []

            def run(command, **kwargs):
                parent = kwargs['cwd'].name
                if command[0] == 'swift':
                    products = [{'name': 'A'}, {'name': 'B'}] if parent == 'Multi' else [{'name': 'A'}]
                    return subprocess.CompletedProcess(command, 0, json.dumps({
                        'name': 'AppSupport' if parent == 'App' else parent,
                        'products': products,
                        'targets': [{'type': 'test'}],
                    }))
                calls.append(command)
                return subprocess.CompletedProcess(command, 0)

            with patch.object(packages.subprocess, 'run', side_effect=run), patch.dict(
                packages.os.environ, {}, clear=False
            ), contextlib.redirect_stdout(io.StringIO()):
                packages.os.environ.pop('GITHUB_STEP_SUMMARY', None)
                self.assertEqual(packages.run_packages('test', ios, destination='x', full=True), 0)
            self.assertTrue(all('-only-testing-tags' not in c for c in calls))
            schemes = [c[c.index('-scheme') + 1] for c in calls]
            self.assertEqual(schemes, ['Multi-Package', 'Single', 'AppSupport'])

    def test_manifest_failure_does_not_stop_other_packages_and_builds_packages_without_tests(self):
        with tempfile.TemporaryDirectory() as directory:
            ios = Path(directory)
            for name in ('Modules/Broken', 'Modules/Empty', 'App'):
                (ios / name).mkdir(parents=True)
                (ios / name / 'Package.swift').touch()
            commands = []

            def run(command, **kwargs):
                parent = kwargs['cwd'].name
                if command[0] == 'swift':
                    if parent == 'Broken':
                        raise subprocess.CalledProcessError(1, command)
                    return subprocess.CompletedProcess(command, 0, json.dumps({
                        'name': 'AppSupport', 'targets': [] if parent == 'Empty' else [{'type': 'test'}],
                    }))
                commands.append(command)
                return subprocess.CompletedProcess(command, 0)

            with patch.object(packages.subprocess, 'run', side_effect=run), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(packages.run_packages('test', ios, 'platform=iOS Simulator,id=chosen', full=True), 1)
            self.assertEqual([c[1] for c in commands], ['build', 'test'])
            self.assertIn('generic/platform=iOS Simulator', commands[0])
            self.assertIn('platform=iOS Simulator,id=chosen', commands[1])
            self.assertIn('| Modules/Empty | PASS | build |', (ios / 'build/test-logs/summary.md').read_text())

    def test_simulator_preference_fallback_and_unavailable_devices(self):
        def device(name, udid, available=True):
            return {'name': name, 'udid': udid, 'isAvailable': available}

        devices = {
            'com.apple.CoreSimulator.SimRuntime.iOS-26-0': [device('iPhone 17 Pro', 'preferred')],
            'com.apple.CoreSimulator.SimRuntime.iOS-27-0': [
                device('iPhone 18', 'newest'), device('iPhone 18 Pro', 'missing', False),
            ],
        }
        self.assertTrue(packages.simulator_destination(devices).endswith('id=preferred'))
        del devices['com.apple.CoreSimulator.SimRuntime.iOS-26-0']
        self.assertTrue(packages.simulator_destination(devices).endswith('id=newest'))
        with self.assertRaisesRegex(RuntimeError, 'No available iPhone'):
            packages.simulator_destination({})
