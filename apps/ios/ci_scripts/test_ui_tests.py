"""Dispatch workflow and UI target contracts, without Apple tools."""
import json
import os
import plistlib
import re
import subprocess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import yaml
from ui_tests import ui_command, boot_simulator

ROOT = Path(__file__).resolve().parents[3]


def swift_group_end(source, start):
    """End of a Swift delimiter group, ignoring strings and comments."""
    pairs = {'(': ')', '{': '}', '[': ']'}
    stack = []
    tokens = r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|[(){}\[\]]'
    for match in re.finditer(tokens, source[start:]):
        token = match.group()
        if token in pairs:
            stack.append(pairs[token])
        elif token in pairs.values():
            if not stack or stack.pop() != token:
                raise AssertionError('Unbalanced Swift group')
            if not stack:
                return start + match.end()
    raise AssertionError('Unclosed Swift group')


def confirmation_cancel_identifiers(source, constants):
    """Find identifiers on cancel Buttons in confirmationDialog actions."""
    identifiers = set()
    for dialog in re.finditer(r'\.confirmationDialog\s*\(', source):
        start = dialog.end() - 1
        end = swift_group_end(source, start)
        trailing = re.match(r'\s*\{', source[end:])
        if trailing:
            end = swift_group_end(source, end + trailing.end() - 1)
        actions = source[start:end]
        for button in re.finditer(r'\bButton\s*\(', actions):
            head = button.end() - 1
            cursor = swift_group_end(actions, head)
            if not re.search(r'role\s*:\s*\.cancel\b', actions[head:cursor]):
                continue
            action = re.match(r'\s*\{', actions[cursor:])
            if action:
                cursor = swift_group_end(actions, cursor + action.end() - 1)
            label = re.match(r'\s*label\s*:\s*\{', actions[cursor:])
            if label:
                cursor = swift_group_end(actions, cursor + label.end() - 1)
            while modifier := re.match(r'\s*\.(\w+)\s*\(', actions[cursor:]):
                opening = cursor + modifier.end() - 1
                cursor = swift_group_end(actions, opening)
                if modifier[1] == 'accessibilityIdentifier':
                    value = actions[opening + 1:cursor - 1].strip()
                    if value.startswith('TrainingID.'):
                        identifiers.add(constants[value.split('.', 1)[1]])
                    else:
                        identifiers.add(json.loads(value))
    return identifiers


class UITestWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load((ROOT / '.github/workflows/ios.yml').read_text())
        self.project = yaml.safe_load((ROOT / 'apps/ios/project.yml').read_text())

    def test_simulator_ui_target_and_scheme(self):
        target = self.project['targets']['HexUITests']
        self.assertEqual(target['type'], 'bundle.ui-testing')
        self.assertEqual(target['dependencies'], [{'target': 'Hex'}])
        self.assertEqual(self.project['schemes']['HexUITests']['test']['targets'], ['HexUITests'])
        with patch.dict(os.environ, {'HEX_API_BASE_URL': 'https://custom.invalid'}):
            command = ui_command('platform=iOS Simulator,id=fixture')
        self.assertIn('platform=iOS Simulator,id=fixture', command)
        self.assertIn('HEX_API_BASE_URL=https://custom.invalid', command)
        self.assertIn('-resultBundlePath', command)
        self.assertEqual(command[command.index('-test-timeouts-enabled') + 1], 'YES')
        self.assertEqual(command[command.index('-default-test-execution-time-allowance') + 1], '600')
        self.assertEqual(command[command.index('-maximum-test-execution-time-allowance') + 1], '600')

    def test_smoke_filters_select_existing_flows_and_full_runs_everything(self):
        destination = 'platform=iOS Simulator,id=fixture'
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        methods = ['testRecordUploadAndOpenCapture', 'testReviewBoards', 'testScanWarnings', 'testPlaceStates', 'testExpert', 'testSettingsLiveSplatToggle', 'testSimulatedFlight']
        for method in methods:
            start = source.index(f'func {method}()')
            flow = source[start:swift_group_end(source, source.index('{', start))]
            self.assertNotIn('home.globe', flow)
        expected = [f'-only-testing:HexUITests/HexUITests/{name}' for name in methods]
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ):
            products = Path(directory)
            run = products / 'HexUITests_iphonesimulator26.6-arm64.xctestrun'
            run.touch()
            for source_dir in (None, products):
                os.environ.pop('FULL_UI_TESTS', None)
                smoke = ui_command(destination, products=source_dir)
                self.assertEqual([arg for arg in smoke if arg.startswith('-only-testing')], expected)
                os.environ['FULL_UI_TESTS'] = 'false'
                self.assertEqual(ui_command(destination, products=source_dir), smoke)
                os.environ['FULL_UI_TESTS'] = 'true'
                full = ui_command(destination, products=source_dir)
                self.assertEqual(full, [arg for arg in smoke if arg not in expected])
                self.assertFalse(any(arg.startswith('-skip-testing') for arg in full))
                if source_dir:
                    self.assertEqual(full[:4], ['xcodebuild', 'test-without-building', '-xctestrun', str(run)])
                    self.assertNotIn('-scheme', full)
                    self.assertNotIn('-project', full)
                    self.assertNotIn('-derivedDataPath', full)
                    self.assertIn(destination, full)
                    self.assertEqual(full.count('600'), 2)

    def test_missing_or_ambiguous_products_do_not_fall_back_to_a_build(self):
        with tempfile.TemporaryDirectory() as directory:
            products = Path(directory)
            with self.assertRaisesRegex(ValueError, 'one .xctestrun'):
                ui_command('fixture', products=products)
            for name in ('cached', 'current'):
                (products / f'{name}.xctestrun').touch()
            with self.assertRaisesRegex(ValueError, 'one .xctestrun'):
                ui_command('fixture', products=products)

    def test_ui_products_relocate_with_the_runner_and_executable_modes(self):
        jobs = self.workflow['jobs']
        app = jobs['app']['steps']
        ui = jobs['ui-tests']['steps']
        build = next(s for s in app if s.get('name') == 'Build without signing')
        self.assertIn('xcodebuild build-for-testing -project Hex.xcodeproj -scheme HexUITests', build['run'])
        self.assertIn('-derivedDataPath build/DerivedData', build['run'])
        self.assertEqual(self.project['schemes']['HexUITests']['build']['targets']['Hex'], 'all')
        pack = next(s for s in app if s.get('name') == 'Pack UI test products')
        self.assertEqual(pack['env']['FULL_UI_TESTS'], '${{ inputs.full_ui_tests }}')
        share = next(s for s in app if s.get('name') == 'Share UI test products')['with']
        fetch = next(s for s in ui if s.get('uses') == 'actions/download-artifact@v4')['with']
        self.assertEqual(share['name'], fetch['name'])
        self.assertEqual(share['path'], fetch['path'] + '/HexUITests.tar')
        self.assertEqual(share['retention-days'], 1)
        self.assertEqual(share['if-no-files-found'], 'error')
        restore = next(s for s in ui if s.get('name') == 'Restore UI test products')
        runner = next(s for s in ui if '--products' in s.get('run', ''))
        self.assertNotIn('xcodegen', str(ui))
        with tempfile.TemporaryDirectory() as directory:
            env = dict(os.environ, RUNNER_TEMP=directory)
            source = Path(directory) / 'build machine'
            relative = Path('build/DerivedData/Build/Products')
            products = source / relative
            debug = products / 'Debug-iphonesimulator'
            host = debug / 'HexUITests-Runner.app'
            bundle = host / 'PlugIns/HexUITests.xctest'
            bundle.mkdir(parents=True)
            app_dir = debug / 'Hex.app'
            app_dir.mkdir()
            (app_dir / 'Hex').touch(mode=0o755)
            (app_dir / 'link').symlink_to('Hex')
            paths = dict(TestHostPath='__TESTROOT__/Debug-iphonesimulator/HexUITests-Runner.app',
                         TestBundlePath='__TESTHOST__/PlugIns/HexUITests.xctest',
                         UITargetAppPath='__TESTROOT__/Debug-iphonesimulator/Hex.app')
            (products / 'HexUITests.xctestrun').write_bytes(plistlib.dumps(paths))
            globe = app_dir / 'Globe_Globe.bundle/GlobeWeb/globe-embed.html'
            globe.parent.mkdir(parents=True)
            globe.touch()
            for full in ('false', 'true'):
                env['FULL_UI_TESTS'] = full
                target = Path(directory) / f'test machine {full}'
                target.mkdir()
                for step, cwd in ((pack, source), (restore, target)):
                    subprocess.run(['bash', '-eo', 'pipefail', '-c', step['run']], cwd=cwd, env=env, check=True)
                self.assertEqual((target / globe.relative_to(source)).exists(), full == 'true')
                self.assertTrue((target / (app_dir / 'Hex').relative_to(source)).exists())
            restored = target / runner['run'].split('--products ')[1].strip()
            command = ui_command('fixture', products=restored)
            run = Path(command[command.index('-xctestrun') + 1])
            paths = plistlib.loads(run.read_bytes())
            root = str(run.parent)
            host = paths['TestHostPath'].replace('__TESTROOT__', root)
            self.assertTrue(Path(paths['TestBundlePath'].replace('__TESTHOST__', host)).is_dir())
            app_dir = Path(paths['UITargetAppPath'].replace('__TESTROOT__', root))
            self.assertTrue((app_dir / 'link').is_symlink())
            self.assertTrue(os.access(app_dir / 'Hex', os.X_OK))

    def test_only_the_credential_flow_enters_a_token(self):
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        start = source.index('func testSettingsAndKeychainSignIn()')
        end = swift_group_end(source, source.index('{', start))
        self.assertIn('tap("settings.signIn"', source[start:end])
        self.assertNotIn('tap("settings.signIn"', source[:start] + source[end:])
        self.assertNotIn('secureTextFields["settings.token"].typeText', source[:start] + source[end:])

    def test_settings_smoke_toggles_and_restores_live_splat(self):
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        start = source.index('func testSettingsLiveSplatToggle()')
        flow = source[start:swift_group_end(source, source.index('{', start))]
        self.assertNotIn('.switches', source)
        self.assertIn('app.descendants(matching: .any)["settings.liveSplat"]', flow)
        self.assertEqual(flow.count('scrollUntilHittable(row)'), 2)
        self.assertIn('XCTAssertEqual(row.label, "Live splat")', flow)
        self.assertIn('let wasOn = ["On", "1"].contains(original)', flow)
        self.assertIn('tap("settings.back"', flow)
        self.assertEqual(flow.count('row.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()'), 1)
        self.assertEqual(flow.count('waitFor(changed, on: row)'), 2)
        self.assertEqual(flow.count('tapKnob(row, isOn: !wasOn'), 1)
        self.assertIn('waitFor(switched(wasOn), on: row)', flow)
        self.assertGreaterEqual(flow.count('screenshot('), 2)
        self.assertIn('launchFixture(settings: ["hex.testflight.debugEnabled"])', flow)

    def test_expert_switch_is_tapped_at_its_centre(self):
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        start = source.index('func turnOffExpert()')
        flow = source[start:swift_group_end(source, source.index('{', start))]
        self.assertIn('app.descendants(matching: .any)["expert.enabled"]', flow)
        self.assertIn('XCTAssertEqual(enabled.label, "Expert")', flow)
        self.assertIn('waitFor(switched(true), on: enabled)', flow)
        self.assertIn('enabled.tap()', flow)
        self.assertNotIn('tapKnob', flow)
        self.assertIn('waitFor(switched(false), on: enabled)', flow)

    def test_globe_flows_scroll_to_the_link_in_testing_settings(self):
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        self.assertEqual(source.count('scrollTo("settings.globe")\n    tap("settings.globe"'), 2)

    def test_training_checks_share_before_and_after_the_phone_file_exists(self):
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        start = source.index('func testPhoneTraining')
        flow = source[start:swift_group_end(source, source.index('{', start))]
        self.assertIn('launchFixture(settings: ["hex.testing.scanTools"])', flow)
        self.assertLess(flow.index('XCTAssertFalse(app.buttons["result.share"].exists)'), flow.index('tap("train.begin"'))
        self.assertIn('visible("result.share")', flow)
        self.assertLess(flow.index('visible("result.close"'), flow.index('visible("result.share")'))

    def test_gallery_deletion_uses_file_manager_inside_sendable_closure(self):
        # Linux permits a FileManager capture that the Apple SDK rejects.
        source = (ROOT / 'apps/ios/App/Tests/AfterStopTests.swift').read_text()
        start = source.index('let late = await queue.picture(')
        draw = source[start:swift_group_end(source, source.index('{', start))]
        self.assertNotIn('fm.', draw)
        self.assertIn('FileManager.default.removeItem(at: room)', draw)

    def test_boot_waits_before_testing_and_propagates_boot_failure(self):
        for already_booted in (False, True):
            devices = {'devices': {'runtime': [{'udid': 'fixture'}] if already_booted else []}}
            with patch('ui_tests.subprocess.run') as run:
                run.return_value = SimpleNamespace(stdout=json.dumps(devices))
                boot_simulator('platform=iOS Simulator,id=fixture')
                calls = [call.args[0] for call in run.call_args_list]
                self.assertEqual(['xcrun', 'simctl', 'boot', 'fixture'] in calls, not already_booted)
                self.assertEqual(calls[-1], ['xcrun', 'simctl', 'bootstatus', 'fixture', '-b'])
                self.assertTrue(all(call.kwargs['check'] for call in run.call_args_list))

        failure = subprocess.CalledProcessError(7, ['xcrun', 'simctl', 'boot', 'fixture'])
        with patch('ui_tests.subprocess.run') as run:
            run.side_effect = [SimpleNamespace(stdout='{"devices": {}}'), failure]
            with self.assertRaises(subprocess.CalledProcessError):
                boot_simulator('platform=iOS Simulator,id=fixture')
            self.assertEqual(run.call_count, 2)

    def test_background_boot_and_prebuilt_runner_share_one_checked_device(self):
        steps = self.workflow['jobs']['ui-tests']['steps']
        commands = {s.get('name'): s.get('run') for s in steps}
        for failure in (False, True):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory:
                ios = Path(directory)
                scripts = ios / 'ci_scripts'
                scripts.mkdir()
                for name in ('ui_tests.py', 'packages.py'):
                    (scripts / name).write_bytes((ROOT / 'apps/ios/ci_scripts' / name).read_bytes())
                products = ios / 'build/DerivedData/Build/Products'
                products.mkdir(parents=True)
                (products / 'HexUITests.xctestrun').touch()
                xcrun = ios / 'xcrun'
                xcrun.write_text("""#!/bin/bash
echo "$*" >> calls
case "$*" in
  'simctl list devices available --json')
    echo '{"devices":{"runtime.iOS-26-0":[{"name":"iPhone 17 Pro","isAvailable":true,"udid":"fixture"}]}}' ;;
  'simctl list devices booted --json') echo '{"devices":{}}' ;;
  'simctl boot fixture') exit 0 ;;
  'simctl bootstatus fixture -b') exit "$BOOT_STATUS" ;;
  *) exit 42 ;;
esac
""")
                xcrun.chmod(0o755)
                xcode = ios / 'xcodebuild'
                xcode.write_text('#!/bin/bash\necho "$*" >> calls\nexit 17\n')
                xcode.chmod(0o755)
                env = dict(os.environ, PATH=directory + os.pathsep + os.environ['PATH'],
                           BOOT_STATUS='9' if failure else '0', FULL_UI_TESTS='false')

                def run(name):
                    return subprocess.run(['bash', '-e', '-c', commands[name]], cwd=ios,
                                          env=env, capture_output=True, text=True, timeout=10)

                self.assertEqual(run('Start simulator boot').returncode, 0)
                wait = run('Wait for simulator')
                if failure:
                    self.assertNotEqual(wait.returncode, 0)
                    self.assertIn('CalledProcessError', wait.stdout)
                    self.assertFalse((ios / 'build/ui-destination').exists())
                else:
                    self.assertEqual(wait.returncode, 0, wait.stdout)
                    result = run('Run prebuilt UI tests with screenshots')
                    self.assertEqual(result.returncode, 17, result.stderr)
                    calls = (ios / 'calls').read_text().splitlines()
                    self.assertEqual(calls[-2], 'simctl bootstatus fixture -b')
                    self.assertIn('test-without-building -xctestrun', calls[-1])
                    self.assertIn('-destination platform=iOS Simulator,id=fixture', calls[-1])
                    self.assertEqual(calls[-1].count('-only-testing:'), 7)

    def test_wait_fails_if_the_background_process_dies_without_reporting(self):
        steps = self.workflow['jobs']['ui-tests']['steps']
        wait = next(s for s in steps if s.get('name') == 'Wait for simulator')
        with tempfile.TemporaryDirectory() as directory:
            build = Path(directory) / 'build'
            build.mkdir()
            (build / 'ui-boot.log').write_text('boot interrupted')
            stopped = subprocess.Popen(['true'])
            stopped.wait()
            (build / 'ui-boot.pid').write_text(str(stopped.pid))
            result = subprocess.run(['bash', '-e', '-c', wait['run']], cwd=directory,
                                    capture_output=True, text=True, timeout=3)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('boot interrupted', result.stdout)

    def test_real_public_service_defaults_and_token_propagation(self):
        settings = self.project['settings']['base']
        properties = self.project['targets']['Hex']['info']['properties']
        self.assertEqual(settings['HEX_API_BASE_URL'], 'https://twin-api.fly.dev')
        self.assertEqual(settings['HEX_WEB_BASE_URL'], 'https://twin-web-f57.pages.dev')
        for key in ('HEX_API_BASE_URL', 'HEX_WEB_BASE_URL'):
            self.assertEqual(properties[key], '$(' + key + ')')
        self.assertIn('vars.VITE_API_BASE_URL', self.workflow['env']['HEX_API_BASE_URL'])
        self.assertNotIn('HEX_API_WRITE_TOKEN', properties)
        bundle = next(s for s in self.workflow['jobs']['globe']['steps'] if s.get('name') == 'Bundle local globe')
        self.assertEqual(bundle['env']['VITE_CESIUM_ION_ACCESS_TOKEN'], '${{ secrets.VITE_CESIUM_ION_ACCESS_TOKEN }}')

    def test_screenshots_export_even_after_failure_and_block_testflight(self):
        steps = self.workflow['jobs']['ui-tests']['steps']
        self.assertTrue(any('ui_tests.py' in s.get('run', '') for s in steps))
        export = next(s for s in steps if s.get('name') == 'Export UI screenshots')
        self.assertEqual(export['if'], '${{ always() }}')
        self.assertIn('xcresulttool export attachments', export['run'])
        self.assertIn('--path apps/ios/build/HexUITests.xcresult', export['run'])
        artifact = next(s for s in steps if s.get('with', {}).get('name') == 'ios-ui-screenshots')
        self.assertEqual(artifact['if'], '${{ always() }}')
        result = next(s for s in steps if s.get('with', {}).get('name') == 'ios-ui-result')
        self.assertEqual(result['if'], '${{ always() }}')
        for filename in ('HexUITests.xcresult', 'ui-tests.log', 'ui-boot.log'):
            self.assertIn('apps/ios/build/' + filename, result['with']['path'].splitlines())
        self.assertEqual(self.workflow['jobs']['ui-tests']['needs'], 'app')
        self.assertEqual(self.workflow['jobs']['archive']['needs'], ['app', 'tests', 'ui-tests'])
        self.assertFalse(any('ui_tests.py' in s.get('run', '') for s in self.workflow['jobs']['tests']['steps']))

    def test_fixture_resources_are_debug_only(self):
        script = self.project['targets']['Hex']['postBuildScripts'][0]['script']
        self.assertIn('"$CONFIGURATION" = Debug', script)
        self.assertIn('rm -rf "$fixture_dir"', script)
        self.assertIn('UITestFixtures', script)

    def test_screen_identifiers_preserve_child_controls(self):
        # Run 22 rendered the controls, but SwiftUI propagated camera.screen to
        # every descendant. Declaration-only identifier audits cannot catch that.
        for filename, identifiers in {
            'CameraScreen.swift': ['camera.screen'],
            'HomeScreen.swift': ['capture.detail', 'globe.screen', 'settings.screen'],
        }.items():
            source = (ROOT / 'apps/ios/App' / filename).read_text()
            for identifier in identifiers:
                with self.subTest(identifier=identifier):
                    pattern = (r'\.accessibilityElement\(children: \.contain\)\s*'
                               r'\.accessibilityIdentifier\("' + re.escape(identifier) + r'"\)')
                    self.assertIsNotNone(re.search(pattern, source),
                                         f'{filename}: {identifier} needs its own container')

    def test_ui_fixture_keeps_uikit_presentations_available(self):
        source = (ROOT / 'apps/ios/App/HexApp.swift').read_text()
        # Keep native presentations working while SwiftUI quiets fixture views.
        self.assertNotIn('UIView.setAnimationsEnabled(false)', source)
        self.assertIn('transaction.disablesAnimations = true', source)

    def test_embed_status_icons_keep_height_warning_and_credits(self):
        globe = ROOT / 'apps/ios/Modules/Globe/Sources/Globe/CesiumGlobeView.swift'
        source = globe.read_text()
        self.assertIn('GlobePresentation.install(in: configuration)', source)
        training = (ROOT / 'apps/ios/App/TrainingCloudPreview.swift').read_text()
        self.assertIn('GlobePresentation.install(in: config)', training)
        script = source.split('let source = """', 1)[1].split('"""', 1)[0]
        harness = """
        const assert = require('node:assert/strict');
        const status = {dataset:{}, textContent:'Loading scan'};
        const credits = {textContent:'credit'};
        const nodes = {status, credits};
        const icons = [];
        let ready;
        const document = {
          getElementById: id => nodes[id], body:{append: node => icons.push(node)},
          addEventListener: (_, callback) => { ready = callback; },
          createElement: () => ({style:{}, setAttribute(k,v){ this[k]=v; }})
        };
        class MutationObserver {
          constructor(callback) { this.callback = callback; }
          observe(node) { node.render = this.callback; }
        }
        """
        checks = """
        assert.ok(status.hidden && icons[0].hidden);
        nodes['map-status'] = {dataset:{}, textContent:'Imagery unavailable'};
        ready();
        assert.equal(icons.length, 2);
        assert.equal(icons[1].hidden, false);
        status.textContent = 'Terrain unavailable · height unverified';
        status.render();
        assert.equal(icons[0]['aria-label'], status.textContent);
        assert.equal(icons[0].hidden, false);
        assert.equal(icons[0].textContent, '⚠');
        status.textContent = '';
        status.render();
        assert.ok(icons[0].hidden);
        assert.deepEqual(credits, {textContent:'credit'});
        """
        subprocess.run(['node', '-e', harness + script + checks], check=True)

    def test_globe_back_stays_above_one_stable_map_container(self):
        globe = ROOT / 'apps/ios/Modules/Globe/Sources/Globe'
        view = (globe / 'GlobeView.swift').read_text()
        body = view.split('public var body: some View {', 1)[1].strip()
        # Group distributes overlays and tasks to the changing loading/map branches.
        self.assertTrue(body.startswith('ZStack {'))
        stack = body[:swift_group_end(body, body.index('{'))]
        self.assertNotIn('"globe.back"', stack)
        self.assertEqual(body.count('.accessibilityIdentifier("globe.back")'), 1)
        web = (globe / 'CesiumGlobeView.swift').read_text()
        self.assertIn('webView.accessibilityElementsHidden = uiTestMode', web)

    def test_scan_sheet_identifiers_belong_to_buttons(self):
        source = (ROOT / 'apps/ios/Modules/Globe/Sources/Globe/GlobeView.swift').read_text()
        # Run 23 never presented the Menu. Use ordinary sheet Buttons, including
        # in production, so automation and VoiceOver follow the same controls.
        self.assertNotIn('Menu {', source)
        self.assertNotIn('Picker(', source)
        self.assertIn('Button { showScans = true } label:', source)
        self.assertIn('.sheet(isPresented: $showScans)', source)
        sheet = source.split('.sheet(isPresented: $showScans)', 1)[1]
        self.assertIn('.presentationDetents([.large])', sheet.split('private func scanButton', 1)[0])
        self.assertIn('ForEach(snapshot.property.epochs) { scan in scanButton(scan) }', source)
        self.assertNotIn('Section("Scan")', source)
        self.assertIn('scanButton(scan)', source)
        button = source.split('private func scanButton', 1)[1]
        button = button.split('private func openScan', 1)[0]
        self.assertIn('let scanID = scan.captureId ?? scan.id', button)
        self.assertIn('selectedScan = scanID', button)
        self.assertIn('showScans = false', button)
        self.assertIn('if selectedScan == scanID', button)
        self.assertIn('Label(globeScanDate(scan.observedAt), systemImage: "checkmark")', button)
        self.assertIn('Text(globeScanDate(scan.observedAt))', button)
        self.assertIn('.accessibilityIdentifier("globe.scan.', button)
        self.assertIn('.accessibilityLabel(globeScanDate(scan.observedAt))', button)
        self.assertIn('.frame(minHeight: 44)', button)
        self.assertIn('.frame(maxWidth: .infinity, alignment: .leading)', button)
        self.assertIn('.contentShape(Rectangle())', button)

    def test_ui_queried_cancel_buttons_are_not_in_confirmation_popovers(self):
        ios = ROOT / 'apps/ios'
        tests = (ios / 'UITests/HexUITests.swift').read_text()
        # Include queries as well as taps; use actual TrainingID values, not names.
        used = set(re.findall(r'"([a-z][a-zA-Z0-9]*\.[^"\\]+)"', tests))
        contract = (ios / 'App/Support/TrainingExperience.swift').read_text()
        constants = dict(re.findall(r'static let (\w+) = "([^"]+)"', contract))
        sources = list((ios / 'App').rglob('*.swift'))
        sources += list((ios / 'Modules').glob('*/Sources/**/*.swift'))
        for path in sources:
            with self.subTest(path=path.relative_to(ios)):
                hidden = confirmation_cancel_identifiers(path.read_text(), constants)
                self.assertFalse(used & hidden, f'{path}: iOS popovers hide cancel buttons {used & hidden}')

    def test_cancel_popover_guard_handles_nested_actions_and_ignores_alerts(self):
        source = '''
        .confirmationDialog("Cost?", isPresented: $show) {
          Button("Confirm") { Task { await save() } }
            .accessibilityIdentifier("refine.confirm")
          Button("Cancel", role: .cancel) { /* a } is not a delimiter */ }
            .accessibilityIdentifier(TrainingID.decline)
        } message: { Text("Cost {estimate}") }
        .alert("Cost?", isPresented: $show) {
          Button("Cancel", role: .cancel) {}.accessibilityIdentifier("alert.cancel")
        } message: { Text("Cost") }
        .confirmationDialog("Delete?", isPresented: $delete) {
          Button("Delete", role: .destructive) {}.accessibilityIdentifier("capture.confirmDelete")
          Button("Cancel", role: .cancel) {}
        }
        .confirmationDialog("Choice?", isPresented: $choice, actions: {
          Button(role: .cancel) {} label: { Text("Cancel") }
            .accessibilityIdentifier("choice.cancel")
        })
        '''
        self.assertEqual(confirmation_cancel_identifiers(source, {'decline': 'refine.cancel'}),
                         {'refine.cancel', 'choice.cancel'})

    def test_scan_confirmations_use_icons_and_only_show_the_price_for_cloud(self):
        app = ROOT / 'apps/ios/App'
        for filename in ('TrainingScreen.swift', 'HomeScreen.swift'):
            source = (app / filename).read_text()
            binding = '$refineConfirmation' if filename == 'TrainingScreen.swift' else 'presenting(.refine)'
            self.assertRegex(source, rf'\.sheet\(isPresented: {re.escape(binding)}\) \{{\s*ScanConfirmation\(action: \.refine\)')
            self.assertNotIn('Refine ≈', source)
        home = (app / 'HomeScreen.swift').read_text()
        self.assertRegex(home, r'\.sheet\(isPresented: presenting\(\.delete\), onDismiss: [^\n]+\) \{\s*ScanConfirmation\(action: \.delete\)')
        self.assertNotIn('Delete local scan?', home)
        elements = (app / 'ModelElements.swift').read_text()
        start = elements.index('{', elements.index('struct ScanConfirmation:'))
        dialog = elements[start:swift_group_end(elements, start)]
        # Worded Cancel / Delete-or-Refine buttons plus the cloud price (claude/ui-clarity).
        self.assertEqual(dialog.count('Text('), 3)
        self.assertIn(r'Text("≈ \(CaptureStatus.cloudRefineEstimatedCost)")', dialog)
        self.assertIn('if action == .refine', dialog)
        self.assertIn('Button(role: .cancel) { dismiss() }', dialog)
        self.assertIn('Button(role: action == .delete ? .destructive : nil)', dialog)
        self.assertEqual(dialog.count('confirm()'), 1)
        for symbol in ('trash',):
            self.assertIn(f'"{symbol}"', dialog)
        for name in ('TrainingID.confirm', 'TrainingID.decline', '"capture.confirmDelete"', '"capture.cancelDelete"'):
            self.assertIn(name, dialog)

    def test_gallery_shares_stay_icon_only_and_account_keeps_credentials_collapsed(self):
        home = (ROOT / 'apps/ios/App/HomeScreen.swift').read_text()
        for label, icon in [('Phone PLY', 'iphone'), ('Cloud scan', 'cloud'), ('Share cloud scan', 'cloud')]:
            self.assertNotIn(f'Label("{label}", systemImage:', home)
            self.assertRegex(home, rf'ShareLink\(item: [^\n]+\) \{{ Image\(systemName: "{icon}"\) \}}\s*\.accessibilityLabel\("{label}"\)')
        toggle, expanded = home.split('Button { account.toggle() } label: {', 1)[1].split('if account {', 1)
        self.assertIn('row("Account", "person.crop.circle", HexStyle.ink', toggle)
        self.assertIn('credentials', expanded[:swift_group_end('{' + expanded, 0) - 1])
        start = home.index('{', home.index('private var credentials: some View'))
        controls = home[start:swift_group_end(home, start)]
        self.assertIn('SecureField("Token"', controls)
        self.assertIn('Button("Sign out")', controls)

    def test_smoke_exports_the_nine_approved_boards(self):
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()

        def body(name):
            start = source.index('{', source.index(f'func {name}()'))
            return source[start:swift_group_end(source, start)]

        self.assertNotIn('reviewBoards()', body('testRecordUploadAndOpenCapture'))
        shots = body('testReviewBoards') + body('testSettingsLiveSplatToggle')
        boards = (ROOT / 'apps/ios/design/redesign/reference').glob('*.png')
        expected = {board.stem for board in boards}
        self.assertEqual(len(expected), 9)
        # Both Stop checkpoints now show the place. Still require a separate
        # attachment for the initial mesh and the confirmed transfer.
        after_stop = {'Quality': 'Saved place', 'Building': 'Place with progress'}
        current = {after_stop.get(name, name) for name in expected}
        self.assertEqual(len(current), 9)
        for name in current:
            self.assertIn(f'screenshot("{name}")', shots)
        self.assertLess(shots.index('XCTAssertTrue(rendered, "Missing viewer.canvas")'), shots.index('screenshot("Saved place")'))
        self.assertLess(shots.index('"Uploading 100%"'), shots.index('screenshot("Place with progress")'))

    def test_place_boards_are_isolated_and_wait_for_the_native_viewer(self):
        ios = ROOT / 'apps/ios'
        source = (ios / 'UITests/HexUITests.swift').read_text()

        def body(name):
            start = source.index('{', source.index(f'func {name}('))
            return source[start:swift_group_end(source, start)]

        states, warnings = body('testPlaceStates'), body('testScanWarnings')
        self.assertIn('checkPlaceBoards([', states)
        self.assertIn('checkPlaceBoards([', warnings)
        self.assertNotIn('"Several scans"', warnings)
        self.assertNotIn('"Incomplete"', states)
        flow = states + warnings + body('checkPlaceBoards')
        for state in ('No places', 'Account signed out', 'No scans', 'Not uploaded', 'Uploading 50%',
                      'Building', 'Failed', 'Ready', 'Offline', 'Incomplete', 'Several scans', 'Cloud'):
            self.assertIn(f'"{state}"', flow)
        self.assertIn('visible("viewer.canvas")', flow)
        self.assertIn('rows.element(boundBy: 1).isSelected', flow)
        self.assertIn('rows.element(boundBy: other).tap()', flow)
        self.assertIn('rows.element(boundBy: other).isSelected', flow)
        self.assertIn('rows.element(boundBy: selected).isSelected', flow)
        for state in ('Bare activity line', 'Earlier scan in time', 'Playback', 'Year', 'Row choices'):
            self.assertIn(f'"{state}"', flow)
        self.assertLess(flow.index('visible("activity.past")'), flow.index('screenshot("Earlier scan in time")'))
        fixtures = (ios / 'App/Support/PlaceBoards.swift').read_text()
        self.assertTrue(fixtures.startswith('#if DEBUG'))
        self.assertIn('LaunchMode.current.usesFixtureProviders &&', fixtures)
        self.assertIn('PlaceBoards/Captures', fixtures)
        self.assertNotIn('URLSession', fixtures)

    def test_ui_actions_wait_for_state_and_scroll_to_capture_actions(self):
        source = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        self.assertNotRegex(source, r'\b(?:sleep|usleep|Thread\.sleep)\s*\(')
        self.assertNotIn('Scan picker retry', source)
        self.assertIn('scrollTo("capture.delete")', source)
        self.assertIn('waitFor(NSPredicate(format: "label == %@", "Saved")', source)
        self.assertIn('waitFor(NSPredicate(format: "selected == true")', source)
        self.assertIn('"label CONTAINS %@", "Stored in cloud"', source)

    def test_fixture_transitions_do_not_start_spinners_or_training_animations(self):
        camera = (ROOT / 'apps/ios/App/CameraScreen.swift').read_text()
        training = (ROOT / 'apps/ios/App/TrainingScreen.swift').read_text()
        self.assertIn('private struct CameraActivityIndicator: View', camera)
        self.assertIn('if LaunchMode.current.isUITest {', camera.split('private struct CameraActivityIndicator:', 1)[1])
        self.assertIn('closing && !LaunchMode.current.isUITest', training)
        self.assertNotRegex(training, r'\.animation\(\.ease')
        self.assertEqual(training.count('.animation(reduced || LaunchMode.current.isUITest ? nil : .ease'), 3)

    def test_fixture_rendering_and_catalog_tasks_are_finite(self):
        ios = ROOT / 'apps/ios'
        camera = (ios / 'App/CameraScreen.swift').read_text()
        clock = camera.split('private struct CameraTimeline', 1)[1]
        self.assertRegex(clock, r'if LaunchMode.current.isUITest \{\s*content\(LaunchMode.current.date\(\)\)')
        training = (ios / 'App/TrainingScreen.swift').read_text()
        self.assertRegex(training, r'await model.loadExisting\(\)\s*if LaunchMode.current.isUITest \{ return \}')
        self.assertIn('if LaunchMode.current.isUITest || cloudPollDecision == .stop { return }', training)
        home = (ios / 'App/HomeScreen.swift').read_text()
        gallery = (ios / 'App/PlacesGallery.swift').read_text()
        self.assertIn('if LaunchMode.current.isUITest || capture.cloudReady || capture.local.upload?.uploadComplete != true { return }', gallery)
        self.assertIn('if LaunchMode.current.isUITest || capture.cloudReady { return }', home)
        self.assertIn('if LaunchMode.current.isUITest { return }', camera)

    def test_expert_uses_mesh_hits_and_keeps_the_room_interactive(self):
        ios = ROOT / 'apps/ios'
        place = (ios / 'App/PlaceScreen.swift').read_text()
        sheet = (ios / 'App/ExpertSheet.swift').read_text()
        viewer = (ios / 'App/ScanViewer.swift').read_text()
        tests = (ios / 'UITests/HexUITests.swift').read_text()
        self.assertIn('@AppStorage(ExpertTab.preference) private var expert = false', place)
        self.assertIn('route.restoreExpert(enabled: expert)', place)
        self.assertNotIn('viewer.choices', place)
        self.assertIn('ForEach(viewer.choices', sheet)
        self.assertIn('ShareLink(item: url)', sheet)
        self.assertIn('status.step == "ready"', sheet)
        self.assertIn('!LaunchMode.current.isUITest', sheet)
        self.assertIn('mesh.hit(eye: eye, ray: ray, cuts: cuts)', viewer)
        self.assertIn('controls?.picked(hit)', viewer)
        self.assertIn('pick.require(toFail: focus)', viewer)
        self.assertIn('func testExpert()', tests)
        self.assertIn('let strip = app.scrollViews["expert.tabs"].firstMatch', tests)
        self.assertIn('strip.frame.insetBy(dx: -1, dy: -1)', tests)
        self.assertIn('while !inWindow()', tests)
        self.assertIn('strip.swipeLeft()', tests)
        self.assertNotIn('.isHittable', tests)
        self.assertIn('exists == true AND hittable == true AND enabled == true', tests)
        self.assertIn('proxy.scrollTo(tab, anchor: .center)', sheet)
        self.assertIn('onScrollGeometryChange', sheet)
        self.assertIn('visible("expert.file.mesh.ply")', tests)
        for shot in ('Measured distance', 'Measured height', 'Measured area', 'Expert improve quote',
                     'Expert time', 'Expert events', 'Expert scan', 'Expert camera', 'Expert export', 'Remembered Expert'):
            self.assertIn(f'"{shot}"', tests)

    def test_phone_dock_centres_the_actions_available_without_robot_poses(self):
        app = ROOT / 'apps/ios/App'
        dock = (app / 'PlaceDock.swift').read_text().split('struct PlaceDock: View', 1)[1]
        screen = (app / 'PlaceScreen.swift').read_text()
        self.assertIn('hasPictures: !stills.isEmpty', screen)
        self.assertIn('if hasPictures {', dock)
        self.assertIn('ZStack {', dock)
        self.assertIn('alignment: .leading', dock)
        self.assertIn('if !expertOpen && !sideTime { dock', screen)
        self.assertIn('alignment: .trailing', screen)
        self.assertIn('SimulatedTag()', screen.split('private var header:', 1)[1])
        self.assertIn('if canScan { PlaceScanButton', dock)
        self.assertIn('.frame(maxWidth: .infinity)', dock)
        self.assertNotIn('Spacer(', dock)
        self.assertNotIn('Color.clear', dock)
        self.assertNotIn('"Simulate"', dock + screen)
        # A simulated room must still carry its Simulated tag.
        self.assertIn('place.simulated', screen)
        self.assertNotIn('"place.simulate"', dock + screen)

    def test_reversing_scroll_shortens_both_tile_and_tab_gestures(self):
        flow = (ROOT / 'apps/ios/UITests/HexUITests.swift').read_text()
        self.assertIn('correction.move(scroll,', flow)
        self.assertIn('correction.move(strip,', flow)
        self.assertIn('fraction / 2', flow)
        self.assertIn('withVelocity: .slow', flow)

    def test_returning_tiles_reload_pictures_and_the_badge_leaves_space_for_the_name(self):
        app = ROOT / 'apps/ios/App'
        gallery = (app / 'PlacesGallery.swift').read_text()
        self.assertIn('.task(id: requests', gallery)
        self.assertIn('.onAppear { visibility(visible) }', gallery)
        self.assertIn('.onDisappear { visibility(false) }', gallery)
        home = (app / 'CameraScreen.swift').read_text().split('private var homeHeader:', 1)[1].split('private var scanHeader:', 1)[0]
        self.assertIn('}.padding(.horizontal, 16)\n      simulation', home)
        camera = (app / 'CameraScreen.swift').read_text()
        self.assertEqual(camera.count('CameraHeaderLayout() {'), 2)
        self.assertIn('max(leading.width, trailing.width)', camera)

    def test_connect_moves_to_settings_and_system_links_stay_mounted(self):
        app = ROOT / 'apps/ios/App'
        host = (app / 'DebugMenu.swift').read_text()
        home = (app / 'HomeScreen.swift').read_text()
        gallery = (app / 'PlacesGallery.swift').read_text()
        self.assertNotIn('places.pair', gallery)
        self.assertIn('row("Connect"', home)
        self.assertIn('accessibilityIdentifier("places.pair")', home)
        self.assertIn('connect: { showPair = true }', host)
        self.assertIn('.onOpenURL { receive(.openURL($0)) }', host)
        self.assertIn('receive(.browsingWeb($0.webpageURL))', host)
        self.assertIn('case .pair(let code): pair(code)', host)
        self.assertIn('safeAreaInset(edge: .bottom', gallery)

    def test_opening_picture_reads_the_existing_camera_without_changing_record(self):
        app = ROOT / 'apps/ios/App'
        camera = (app / 'CameraScreen.swift').read_text()
        preview = (app / 'FeaturePointPreview.swift').read_text()
        self.assertIn('CameraOpening(', camera)
        self.assertIn('session?.currentFrame != nil', preview)
        self.assertIn('Image("EmptyRoom")', preview)
        self.assertIn('!model.canRecord || (!usesArea && !model.cameraReady && !model.failed)', camera)

    def test_settings_require_testing_and_keep_accessible_switches(self):
        app = ROOT / 'apps/ios/App'
        home = (app / 'HomeScreen.swift').read_text()
        style = (app / 'HexStyle.swift').read_text()
        self.assertNotIn('CameraExtras.advancedSettings', home)
        self.assertNotIn('testing = true', home)
        self.assertIn('Toggle("Enable testing", isOn: $testingEnabled)', (app / 'DebugMenu.swift').read_text())
        self.assertRegex(home, r'if testingAvailable && testing \{\s+preferences\s+location\s+extra')
        self.assertIn('if testingAvailable || PhoneAccount.shared.auth == nil { credentials', home)
        self.assertIn('toggleStyle(HexToggleStyle(settingsRow: true))', home)
        self.assertIn('.accessibilityLabel("On-phone model").accessibilityIdentifier("model.onPhone")', home)
        self.assertIn('.accessibilityIdentifier("settings.liveSplat")', home)
        self.assertIn('.accessibilityIdentifier("testing.scanTools")', (app / 'DebugMenu.swift').read_text())
        self.assertIn('.accessibilityLabel("Expert").accessibilityIdentifier("expert.enabled")',
                      (app / 'PlaceScreen.swift').read_text())
        self.assertIn('HexSwitchMark(isOn: !viewer.cutaway)', (app / 'ExpertSheet.swift').read_text())
        self.assertIn('HexSwitchMark(isOn: configuration.isOn)', style)
        self.assertNotIn('accessibilityRepresentation', style)
        toggle = style[style.index('struct HexToggleStyle'):]
        self.assertIn('configuration.label', toggle)
        self.assertIn('.contentShape(Rectangle())', toggle)
        self.assertIn('.accessibilityAddTraits(.isToggle)', toggle)
        self.assertIn('.accessibilityValue(configuration.isOn ? "On" : "Off")', toggle)

    def test_place_actions_only_use_existing_retries_and_display_read_only_pictures(self):
        app = ROOT / 'apps/ios/App'
        screen = (app / 'PlaceScreen.swift').read_text()
        self.assertIn('ModelQueue.shared.retry(', screen)
        self.assertIn('CaptureUploadQueue.shared.enqueue(', screen)
        self.assertIn('manual: true', screen)
        self.assertNotIn('refineInCloud(', screen)
        self.assertNotIn('ScanRepair', screen)
        self.assertIn('IncompletePicture(', screen)
        picture = (app / 'IncompletePicture.swift').read_text()
        self.assertIn('PlacePlaceholder(empty: true)', picture)
        self.assertIn('IncompleteMedia.stills(names)', picture)
        self.assertIn('await lastFrame(movie)', picture)
        self.assertNotIn('CapturePreview.image', picture)
        self.assertNotIn('.write(', picture)
        self.assertNotIn('interruptedIcon.font(.largeTitle)', screen)
        tests = (app.parent / 'UITests/HexUITests.swift').read_text()
        flow = tests.split('func testRecordUploadAndOpenCapture()', 1)[1].split('func testPhoneTraining', 1)[0]
        self.assertLess(flow.index('"Cutaway"'), flow.index('tap("viewer.cutaway"'))
        self.assertLess(flow.index('tap("viewer.cutaway"'), flow.index('"Full"'))
        self.assertIn('ScanPlace.galleryOrder(', (app / 'HomeScreen.swift').read_text())
        for name in ('ActivityOptions', 'PlaceScreen', 'PlaceDock', 'HomeScreen'):
            self.assertNotIn('.formatted(date: .abbreviated, time: .shortened)', (app / (name + '.swift')).read_text())

    def test_phone_stills_have_time_and_no_live_treatment(self):
        tray = (ROOT / 'apps/ios/App/PlaceDock.swift').read_text().split('struct CameraTray:')[1].split('struct PlaceDock:')[0]
        self.assertIn('still.picture.date.placeTimestamp(', tray)
        self.assertIn('still.picture.name', tray)
        self.assertNotRegex(tray, r'(?i)\blive\b|teal|LiveDot|PlaceCaption')

    def test_private_preview_cleanup_and_fixture_reset_are_wired(self):
        app = ROOT / 'apps/ios/App'
        home = (app / 'HomeScreen.swift').read_text()
        self.assertRegex(home, r'try FileManager.default.removeItem\(at: capture.local.directory\)\s+'
                               r'ScanPreviewGeometry.removePreviews\(for: capture.local.id,')
        startup = (app / 'HexApp.swift').read_text()
        self.assertIn('ExpertTab.resetForTesting(LaunchMode.current)', startup)
        self.assertRegex(startup, r'Task.detached\(priority: .background\) \{\s+ScanPreviewGeometry.removeOrphans')

    def test_readouts_use_held_exposure_and_classify_history_errors(self):
        app = ROOT / 'apps/ios/App'
        preview = (app / 'FeaturePointPreview.swift').read_text()
        self.assertNotIn('shortfall', preview)
        self.assertIn('feed.camera.exposure(frame)', preview)
        home = (app / 'HomeScreen.swift').read_text()
        self.assertIn('HistoryIssue(error)', home)
        place = (app / 'PlaceScreen.swift').read_text()
        self.assertIn('if viewer.needsRetry(', place)
        self.assertNotIn('else if viewer.needsRetry(', place)
        self.assertNotIn('.id(route.scanID)', home)
        self.assertIn('SettingsScreen(registry: registry, showAccount: true)', (app / 'PlacesGallery.swift').read_text())

    def test_stop_uses_the_native_place_and_keeps_the_recording_boundary(self):
        ios = ROOT / 'apps/ios'
        camera = (ios / 'App/CameraScreen.swift').read_text()
        saved = (ios / 'App/SavedPlace.swift').read_text()
        flow = (ios / 'UITests/HexUITests.swift').read_text()
        preview = (ios / 'App/AfterStopPreview.swift').read_text()
        turntable = (ios / 'App/ScanTurntable.swift').read_text()
        for source in (saved, camera):
            self.assertIn('AfterStopPreview(capture: capture, state: preview, viewer: viewer', source)
        self.assertIn('ScanMeshRenderer(device: device, viewer: true)', preview)
        self.assertIn('NativeMesh.download(feed: feed, version: version)', preview)
        self.assertIn('state.publication', preview)
        self.assertIn('AfterStop.cover(surface: local?.surface', preview)
        self.assertIn('accessibilityIdentifier("build.poster")', preview)
        self.assertIn('.task(id: capture.directory, priority: .userInitiated)', preview)
        self.assertIn('Task.detached(priority: .userInitiated)', preview)
        self.assertIn('command.status == .completed', turntable)
        self.assertIn('retry.failed()', turntable)
        self.assertIn('if waitingForFrame { redrawAfterFrame = true; return }', turntable)
        self.assertIn('else if redrawAfterFrame { redraw() }', turntable)
        self.assertIn('LaunchMode.current.isUITest ? PreviewTrace() : nil', saved)
        for stage in ('task', 'geometry', 'shader library', 'buffers', 'mounted', 'first frame'):
            for edge in ('start', 'end'):
                self.assertIn(f'"{stage} {edge}"', preview + turntable)
        self.assertIn('XCTAttachment(string:', flow)
        self.assertLess(flow.index('while timing?.contains("first frame end")'), flow.index('add(trace)'))
        self.assertLess(flow.index('add(trace)'), flow.index('XCTAssertTrue(timing?.contains'))
        self.assertLess(flow.index('add(trace)'), flow.index('XCTAssertTrue(rendered'))
        self.assertIn('RecordMark(busy: true)', camera)
        self.assertIn('ProgressView()', (ios / 'App/ScanStyle.swift').read_text())
        self.assertIn('metal.preferredFramesPerSecond = 30', turntable)
        self.assertIn('metal.isPaused = !turn', turntable)
        self.assertIn('covered: covered || details', saved)
        self.assertIn('covered: covered || replay', camera)
        self.assertIn('preRecordAccessory: (() -> AnyView)? = nil', camera)
        self.assertIn('ScanReadout.canImprove(scene: sceneID, networked: feed != nil,', saved)
        self.assertIn('ready: server?.step == "ready", failed: failed)', saved)
        self.assertIn('Text("Improve an area")', saved)
        self.assertIn('.accessibilityLabel("Scan more")', saved)
        self.assertIn('if LaunchMode.current.showBuild {', saved)
        for shot in ('After Stop by hand', 'Confirmed path', 'Aligning frames', 'Building surface', 'No stage fraction'):
            self.assertIn(f'"{shot}"', flow)
        self.assertIn('.accessibilityIdentifier("build.improve")', saved)
        for shot in ('Scanning', 'Recording warnings', 'Saved place', 'Place with progress', 'Transfer details'):
            self.assertIn(f'"{shot}"', flow)
        self.assertIn('if choosingOnly { choosingOnly = false; return }', camera)
        self.assertEqual(camera.count('model.toggleRecording()'), 1)
        self.assertEqual(camera.count('model.suspend()'), 2)
        self.assertIn('if !model.usesLiveCapture || !model.capturePhase.preservesSession', camera)
        self.assertIn('await model.followFrameCount()', camera)
        self.assertIn('resume: model.resumeScan, close: model.dismissCapture', camera)
        self.assertIn('ScanReadout.coverage(model.surfaceCredit', camera)
        self.assertIn('ScanGuidance.hint(for: model.motionLevel)', camera)
        self.assertIn('let count = model.stillCount', camera)
        self.assertIn('await RecoveredBuild.shared.submit(directory, configuration: configuration)', saved)
        for source in (camera, saved):
            self.assertEqual(source.count('await queue.refresh(capture, reconcile: true)'), 1)
            self.assertEqual(source.count('await queue.enqueue(capture, siteName: siteName, siteID: siteID, manual: manual)'), 1)
        inset = (ios / 'App/FeaturePointPreview.swift').read_text()
        self.assertIn('ar.session.delegate === feed', inset)
        self.assertNotRegex(inset, r'\.delegate\s*=(?!=)|\.run\(|\.pause\(|\.offer\(')

    def test_queried_controls_keep_their_accessibility_constructs(self):
        ios = ROOT / 'apps/ios'
        camera = (ios / 'App/CameraScreen.swift').read_text()
        home = (ios / 'App/HomeScreen.swift').read_text()
        training = (ios / 'App/TrainingScreen.swift').read_text()
        build = (ios / 'App/SavedPlace.swift').read_text()
        self.assertNotIn('TrainingID.start', camera)
        # Source-level guards complement the identifier inventory: Text, Image and
        # Button are not interchangeable in XCUI queries (run 23 refine.progress).
        cases = [
            (home, r'SecureField\("Token"[\s\S]*?\.accessibilityIdentifier\("settings.token"\)'),
            (home, r'Button \{[\s\S]*?\.accessibilityLabel\(saved \? "Saved" : "Sign in"\)[\s\S]*?\.accessibilityIdentifier\("settings.signIn"\)'),
            (home, r'Button\("Sign out"\)[\s\S]*?\.accessibilityIdentifier\("settings.signOut"\)'),
            (home, r'Image\(systemName: "switch.2"\)\.accessibilityLabel\("Providers"\)\s*\.accessibilityIdentifier\("settings.providers"\)\s*\.accessibilityValue\('),
            (home, r'Image\(systemName: "server.rack"\)\.accessibilityLabel\("Server"\)[\s\S]*?\.accessibilityIdentifier\("settings.server"\)'),
            (home, r'Image\(systemName: "iphone"\)\.accessibilityLabel\("Phone splat"\)\s*\.accessibilityIdentifier\(TrainingID.phoneBadge\)'),
            (home, r'Image\(systemName: "cloud.fill"\)\.accessibilityLabel\("Cloud splat"\)\s*\.accessibilityIdentifier\(TrainingID.cloudBadge\)'),
            ((ios / 'App/PlaceScreen.swift').read_text(),
             r'Button \{\s*if route.scanID != capture.id \{\s*presentViewer = PlaceViewer\(\)\s*refreshed = nil\s*\}\s*clock.live\([^\n]+\s*route.open\(place, scan: capture.id\)\s*\}[\s\S]*?\.accessibilityIdentifier\("capture.row.'),
            (camera, r'Button \{\s*wantsDrone = false\s*record\(\)\s*\} label:[\s\S]*?\.accessibilityIdentifier\(model.recording \? "scan.stop" : "home.record"\)'),
            # Train on phone lives in scan options; the post-scan screen has no sparkle button.
            (home, r'Button \{ operation.active = \.training \}[\s\S]*?\.accessibilityIdentifier\(TrainingID.start\)'),
            (build, r'ProgressLine[\s\S]*?\.accessibilityValue\(status.label\)\s*\.accessibilityIdentifier\("build.step"\)'),
            (camera, r'Button\(action: done\)[\s\S]*?\.accessibilityIdentifier\("upload.done"\)'),
            (camera, r'\.accessibilityLabel\("Subject \\\(pin.id \+ 1\)"\)\s*\.accessibilityIdentifier\("answer.pin.'),
            (training, r'ShareLink\(item: url\)[^\n]*\n\s*\.accessibilityLabel\("Share splat"\)\.accessibilityIdentifier\(TrainingID.share\)'),
        ]
        for source, pattern in cases:
            with self.subTest(pattern=pattern):
                self.assertIsNotNone(re.search(pattern, source))
        self.assertIn('app.secureTextFields[id].firstMatch : app.buttons[id].firstMatch',
                      (ios / 'UITests/HexUITests.swift').read_text())

    def test_unsigned_fixture_credentials_bypass_security_before_keychain_access(self):
        source = (ROOT / 'apps/ios/App/Support/APICredentials.swift').read_text()
        self.assertIn('#if DEBUG\n    private static let uiTestTokenStore', source)
        self.assertIn('mode.isUITest ? UITestTokenStore() : nil', source)
        read = source.split('static var writeToken: String {', 1)[1]
        write = source.split('static func setWriteToken(_ value: String) throws {', 1)[1]
        self.assertLess(read.index('if let uiTestTokenStore'), read.index('SecItemCopyMatching'))
        self.assertLess(write.index('uiTestTokenStore.setWriteToken(value)'), write.index('SecItemDelete'))

    def test_training_status_has_one_explicit_accessible_label(self):
        source = (ROOT / 'apps/ios/App/TrainingScreen.swift').read_text()
        status = source.split('Label(cloudLabel, systemImage:', 1)[1]
        status = status.split('.accessibilityIdentifier(TrainingID.refineProgress)', 1)[0]
        # Label's image must not also match refine.progress as the first element.
        self.assertIn('.accessibilityElement(children: .ignore)', status)
        self.assertIn('.accessibilityLabel(cloudLabel)', status)

    def test_new_place_opens_the_authorized_camera_without_starting_a_recording(self):
        # The simulator fixture bypasses the real camera-entry gate.
        app = ROOT / 'apps/ios/App'
        host = (app / 'DebugMenu.swift').read_text()
        self.assertIn('open(row, start: row != nil)', host)
        camera = (app / 'CameraScreen.swift').read_text()
        appear = camera.split('.onAppear {', 1)[1].split('.onChange(', 1)[0]
        self.assertIn('if !model.scanRequested && allowed && needsCameraEntry && !building', appear)
        self.assertIn('openCamera()', appear)

    def test_fixture_preview_task_has_content_before_image_loads(self):
        source = (ROOT / 'apps/ios/App/CameraScreen.swift').read_text()
        preview = source.split('@ViewBuilder private var cameraSurface:', 1)[1]
        preview = preview.split('if model.recording,', 1)[0]
        # A task on Group { if let image { ... } } has no view to attach to
        # initially. It must run before the image or the first replay frame exists.
        self.assertRegex(preview, r'ZStack\s*\{\s*HexStyle\.bg\s+if let fixtureBackground')
        self.assertIn('.task(id: scenePhase)', preview)
        self.assertIn('model.beginUITestPreview(size: geometry.size)', preview)

    def test_ui_identifiers_resolve_to_app_accessibility_identifiers(self):
        ios = ROOT / 'apps/ios'
        tests = (ios / 'UITests/HexUITests.swift').read_text()
        sources = list((ios / 'App').rglob('*.swift'))
        sources += list((ios / 'Modules').glob('*/Sources/**/*.swift'))
        declared = []
        contract = (ios / 'App/Support/TrainingExperience.swift').read_text()
        constants = dict(re.findall(r'static let (\w+) = "([^"]+)"', contract))
        for path in sources:
            source = path.read_text()
            # The Metal canvas assigns its UIKit identifier after its first draw.
            declared.extend(re.escape(name) for name in re.findall(
                r'\.accessibilityIdentifier\s*=\s*"([^"]+)"', source))
            # Include both arms of the two identifier ternaries in CameraScreen.
            # Build B keeps its public identifier constants in a portable enum.
            for name in re.findall(r'\bTrainingID\.(\w+)', source):
                if name in constants:
                    declared.append(re.escape(constants[name]))
            for expression in re.findall(r'\.accessibilityIdentifier\(([^\n]*(?:\n\s*"[^\n]*)?)', source):
                for identifier in re.findall(r'"([^"]+)"', expression):
                    literal = identifier.split('\\(', 1)[0]
                    pattern = re.escape(literal)
                    if literal != identifier:
                        pattern += '.*'
                    declared.append(pattern)
        used = set(re.findall(
            r'"((?:home|activity|expert|place|places|pair|quality|scan|fixture|splat|upload|capture|captures|viewer|globe|ask|answer|entity|settings|train|result|inplace|refine)\.[^"\\]+)"',
            tests,
        ))
        self.assertGreater(len(used), 25)
        # Removed controls stay asserted absent by ID; those IDs need no declaration.
        tests_without_absent = re.sub(
            r'XCTAssertFalse\(app\.descendants\(matching: \.any\)\["[^"]+"\]\.exists\)', '', tests)
        absent_only = {i for i in used if f'"{i}"' not in tests_without_absent}
        for identifier in used - absent_only:
            with self.subTest(identifier=identifier):
                # capture.row. is an NSPredicate prefix; all other values are exact IDs.
                if identifier.endswith('.'):
                    self.assertTrue(any(p.startswith(re.escape(identifier)) for p in declared))
                else:
                    self.assertTrue(any(re.fullmatch(p, identifier) for p in declared), identifier)


if __name__ == '__main__':
    unittest.main()
