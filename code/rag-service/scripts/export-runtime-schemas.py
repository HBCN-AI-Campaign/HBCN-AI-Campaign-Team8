"""Export/check the schemas bundled with the RAG machine runtime; no model calls."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.runtime_schemas import schema_manifest

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
path = ROOT / "machine-runtime" / "schemas.json"
content = json.dumps(schema_manifest(), ensure_ascii=False, indent=2) + "\n"
if args.check:
    if not path.is_file() or path.read_text(encoding="utf-8") != content:
        raise SystemExit("RAG machine schemas differ; review/export before building runtime")
    print("RAG machine schemas match Python models")
else:
    path.parent.mkdir(exist_ok=True)
    path.write_text(content, encoding="utf-8")
    print("Exported RAG machine schemas (no model calls)")
