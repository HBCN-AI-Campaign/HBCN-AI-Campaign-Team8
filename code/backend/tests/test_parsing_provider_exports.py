"""Renaming or dropping a provider must not silently break consumers outside the package.

The business acceptance launcher is not covered by any behavioural test, so when a merge brought a
provider set without `HSBCSemanticProvider` it kept importing a name that no longer existed and only
failed at startup. This guard is deliberately static and cheap: every name imported from
`app.parsing.providers` anywhere under the backend must exist on the module.
"""
import ast
from pathlib import Path
import unittest

import app.parsing.providers as providers

BACKEND = Path(__file__).resolve().parents[1]
SCANNED = ("app", "scripts", "tests")


def source_files():
    for directory in SCANNED:
        for path in sorted((BACKEND / directory).rglob("*.py")):
            if "__pycache__" not in path.parts:
                yield path


def imported_names(path):
    """Names this file imports from app.parsing.providers, including relative form."""
    names = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        absolute = module == "app.parsing.providers"
        relative = node.level == 1 and module == "providers" and "app/parsing" in path.as_posix()
        if not (absolute or relative):
            continue
        names.update(alias.name for alias in node.names if alias.name != "*")
    return names


class ProviderExportGuardTests(unittest.TestCase):
    def test_every_imported_provider_exists(self):
        missing = []
        for path in source_files():
            for name in imported_names(path):
                if not hasattr(providers, name):
                    missing.append(f"{path.relative_to(BACKEND).as_posix()} imports {name}")
        self.assertEqual(missing, [], "imported provider names that no longer exist: " + "; ".join(missing))

    def test_the_scan_actually_finds_imports(self):
        # A guard that silently scans nothing would pass while covering nothing.
        found = {name for path in source_files() for name in imported_names(path)}
        self.assertTrue(found, "no provider imports found to check")
        self.assertIn("RoutedOcrProvider", found)


if __name__ == "__main__":
    unittest.main()