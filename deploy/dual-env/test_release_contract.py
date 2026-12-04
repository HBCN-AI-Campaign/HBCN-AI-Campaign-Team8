import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from release_contract import finalize_stage, inspect_release


class ReleaseContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.link_test_mode = 'native'
        probe = self.root / 'symlink-probe'
        try:
            probe.symlink_to(self.root, target_is_directory=True)
            probe.unlink()
        except OSError as error:
            if getattr(error, 'winerror', None) != 1314:
                raise
            # Windows account lacks SeCreateSymbolicLinkPrivilege. Exercise the
            # actual filesystem/atomic writes, mocking only the symlink system calls.
            self.link_test_mode = 'mocked Windows symlink calls'
            links = {}
            real_resolve, real_is_symlink = Path.resolve, Path.is_symlink
            def symlink_to(path, target, target_is_directory=False):
                links[str(path)] = Path(target)
            def is_symlink(path):
                return str(path) in links or real_is_symlink(path)
            def resolve(path, strict=False):
                return real_resolve(links.get(str(path), path), strict=strict)
            for name, method in [('symlink_to', symlink_to), ('is_symlink', is_symlink), ('resolve', resolve)]:
                patcher = patch.object(Path, name, method)
                patcher.start()
                self.addCleanup(patcher.stop)
        self.commit = 'a' * 40
        self.release = self.root / 'releases' / self.commit
        self.data = self.root / 'data'
        for path in ['code/backend', 'code/frontend/dist', 'code/assistant-runtime/dist']:
            (self.release / path).mkdir(parents=True)
        (self.data / 'uploads').mkdir(parents=True)
        (self.data / 'cache/parser-data').mkdir(parents=True)
        (self.release / 'code/frontend/dist/index.html').write_text('app')
        (self.release / 'code/assistant-runtime/dist/index.js').write_text('runtime')
        (self.release / 'source-manifest.json').write_text(json.dumps({'commit': self.commit, 'environment': 'preview', 'source_branch': 'main'}))

    def test_normal_stage_then_activate_contract(self):
        finalize_stage(self.release, self.data, self.commit, 'preview')
        inspect_release(self.release, self.data, self.commit, 'preview')
        self.assertEqual((self.release / '.hbcn-release-ready').read_text().strip(), self.commit)

    def test_missing_marker_rejected(self):
        finalize_stage(self.release, self.data, self.commit, 'preview')
        (self.release / '.hbcn-release-ready').unlink()
        with self.assertRaises(FileNotFoundError):
            inspect_release(self.release, self.data, self.commit, 'preview')

    def test_wrong_marker_rejected(self):
        finalize_stage(self.release, self.data, self.commit, 'preview')
        (self.release / '.hbcn-release-ready').write_text('b' * 40)
        with self.assertRaisesRegex(AssertionError, 'READY_MARKER_MISMATCH'):
            inspect_release(self.release, self.data, self.commit, 'preview')

    def test_wrong_link_rejected_without_repair(self):
        wrong = self.root / 'other-data'
        wrong.mkdir()
        link = self.release / 'code/backend/parser_data'
        link.symlink_to(wrong, target_is_directory=True)
        with self.assertRaisesRegex(AssertionError, 'PERSISTENT_LINK_MISMATCH'):
            finalize_stage(self.release, self.data, self.commit, 'preview')
        self.assertEqual(link.resolve(), wrong.resolve())
        self.assertFalse((self.release / 'code/backend/uploads').exists())
        self.assertFalse((self.release / '.hbcn-release-ready').exists())

    def test_entity_not_overwritten(self):
        entity = self.release / 'code/backend/uploads'
        entity.mkdir()
        (entity / 'keep').write_text('preserved')
        with self.assertRaisesRegex(AssertionError, 'PERSISTENT_LINK_COLLISION'):
            finalize_stage(self.release, self.data, self.commit, 'preview')
        self.assertEqual((entity / 'keep').read_text(), 'preserved')

    def test_missing_target_rejected(self):
        (self.data / 'cache/parser-data').rmdir()
        with self.assertRaisesRegex(AssertionError, 'PERSISTENT_TARGET_MISSING'):
            finalize_stage(self.release, self.data, self.commit, 'preview')
        self.assertFalse((self.release / 'code/backend/uploads').exists())


if __name__ == '__main__':
    unittest.main()
