"""Regression: the actual archive retains nested runtime modules and rule data."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

class PackageClosureTest(unittest.TestCase):
    def test_final_tar_contains_nested_runtime_and_rule_json(self):
        script = Path(__file__).with_name('package-release.py')
        spec = importlib.util.spec_from_file_location('release_package', script)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / 'repo'; root.mkdir()
            def git(*args):
                return subprocess.check_output(['git', *args], cwd=root, stderr=subprocess.DEVNULL, text=True).strip()
            git('init', '-b', 'main'); git('config', 'user.email', 'test@example.invalid'); git('config', 'user.name', 'Archive test')
            extra = ['code/backend/app/nested/deeper/module.py', 'code/backend/assistant-skills/example/SKILL.md',
                     'code/assistant-runtime/.opencode/skills/example/SKILL.md']
            for name in [*module.REQUIRED, *extra]:
                p = root / name; p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text('{}\n' if p.suffix == '.json' else '# archive fixture\n', encoding='utf-8')
            git('add', '.'); git('commit', '-m', 'Fixture'); commit = git('rev-parse', 'HEAD')
            git('remote', 'add', 'origin', str(root))
            output = Path(temp) / 'release.tar.gz'
            with patch.object(module, 'ROOT', root), patch.object(sys, 'argv', ['package-release.py', '--commit', commit, '--environment', 'preview', '--output', str(output)]):
                module.main()
            with tarfile.open(output) as archive:
                names = archive.getnames()
                self.assertIn(extra[0], names)
                rule = 'code/backend/app/rule_management/data/team9.json'
                self.assertEqual(json.load(archive.extractfile(rule)), {})
                manifest = json.load(archive.extractfile('source-manifest.json'))
                self.assertIn(extra[0], manifest['files'])

if __name__ == '__main__': unittest.main()
