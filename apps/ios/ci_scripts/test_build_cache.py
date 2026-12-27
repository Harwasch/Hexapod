"""Check the cold, exact-hit and fallback paths without starting Xcode."""

import os
from pathlib import Path
import tempfile
import unittest

import yaml

import build_cache


class CacheTests(unittest.TestCase):
    def test_only_byte_identical_paths_recover_their_original_times(self):
        with tempfile.TemporaryDirectory() as root:
            ios = Path(root)
            source = ios / 'App/App.swift'
            resource = ios / 'Modules/Globe/Resources/GlobeWeb/index.html'
            shader = ios / 'Modules/LiveSplat/Shaders/Test.metal'
            for path in (source, resource, shader):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('one')
                os.utime(path, (100, 100))
            before = build_cache.fingerprint(ios)
            build_cache.restore_times(ios, before)
            resource.write_text('two')
            shader.rename(shader.with_name('Moved.metal'))
            for path in (source, resource, shader.with_name('Moved.metal')):
                os.utime(path, (200, 200))
            after = build_cache.fingerprint(ios)
            self.assertNotEqual(before, after)
            build_cache.restore_times(ios, after)
            self.assertEqual(source.stat().st_mtime, 100)
            self.assertEqual(resource.stat().st_mtime, 200)
            self.assertEqual(shader.with_name('Moved.metal').stat().st_mtime, 200)
            self.assertFalse(shader.exists())

    def test_only_unsigned_jobs_save_and_clean_runs_can_refresh_immutable_entries(self):
        workflow = yaml.safe_load((build_cache.IOS.parents[1] / '.github/workflows/ios.yml').read_text())
        inputs = workflow.get('on', workflow.get(True))['workflow_dispatch']['inputs']
        self.assertIs(inputs['clean_build']['default'], False)
        self.assertEqual(inputs['clean_build']['type'], 'boolean')
        writers = []
        for name in ('app', 'tests', 'archive'):
            job = workflow['jobs'][name]
            steps = job['steps']
            select = next(s for s in steps if s.get('id') == 'xcode')
            for manifest in ('Package.swift', 'Package.resolved', 'project.yml'):
                self.assertIn(manifest, select['env']['MANIFESTS'])
            for value in ('RUNNER_OS', 'RUNNER_ARCH', 'xcodebuild -version', '$version', 'MANIFESTS'):
                self.assertIn(value, select['run'])
            for step in steps:
                if step.get('uses') == 'actions/cache/restore@v4':
                    self.assertIn('!inputs.clean_build', step['if'])
                if step.get('uses') == 'actions/cache/save@v4':
                    writers.append(name)
                    self.assertIn('inputs.clean_build ||', step['if'])
                    self.assertIn('cache-matched-key', step['if'])
            if name == 'archive':
                continue
            restore = next(s for s in steps if s.get('id') == 'compiled')
            save = next(s for s in steps if s.get('name') == 'Save compiled modules')
            keys = next(s for s in steps if s.get('id') == 'keys')
            self.assertIn('steps.xcode.outputs.toolchain', keys['run'])
            self.assertIn('$CACHE_SCOPE', keys['run'])
            self.assertIn('build_cache.py hash', keys['run'])
            self.assertIn('matrix.shard' if name == 'tests' else 'app', job['env']['CACHE_SCOPE'])
            self.assertEqual(restore['with']['restore-keys'].splitlines(), [
                '${{ steps.keys.outputs.exact }}', '${{ steps.keys.outputs.prefix }}'])
            self.assertIn('github.run_attempt', save['with']['key'])
            for field in ('key', 'path'):
                self.assertEqual(restore['with'][field], save['with'][field])
            paths = save['with']['path'].splitlines()
            for base in ('build', 'Modules/*/.build', 'App/.build'):
                self.assertIn(f'apps/ios/{base}/DerivedData/Build/Intermediates.noindex', paths)
            self.assertTrue(all(p.endswith(('Intermediates.noindex', 'ModuleCache.noindex', 'input-times.json'))
                                for p in paths))
        self.assertEqual(writers, ['app', 'app', 'tests'])
