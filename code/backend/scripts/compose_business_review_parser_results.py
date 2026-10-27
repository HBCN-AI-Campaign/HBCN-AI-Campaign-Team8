"""Assemble versioned real parser runs for offline acceptance; never merge fields.

Replace a complete document only when type, filename and original SHA256 match.
Keep component run hashes/implementations; a mixed run has no single parser build.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path


def read_component(path):
    path=Path(path)
    content=path.read_bytes();data=json.loads(content)
    if data.get("implementation_changed_during_run"):
        raise ValueError("Parser implementation changed during component run")
    start=data.get("implementation_sha256");end=data.get("implementation_end_sha256")
    if (not isinstance(start,str) or len(start)!=64
            or any(c not in '0123456789abcdef' for c in start)
            or (end is not None and end!=start)):
        raise ValueError("Component implementation fingerprint is invalid")
    docs=data.get("documents")
    if not isinstance(docs,list) or not docs:raise ValueError("Component documents are missing")
    types=[d.get("type_code") for d in docs]
    if None in types or len(set(types))!=len(types):raise ValueError("Component document types must be unique")
    for doc in docs:
        digest=doc.get("source_sha256")
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError("Original document hash is invalid")
        if not doc.get("source_filename") or not isinstance(doc.get("fields"),list):
            raise ValueError("Document identity or fields are missing")
    provenance=dict(path=path.resolve().as_posix(),sha256=hashlib.sha256(content).hexdigest(),
        implementation_sha256=start,offline=data.get("offline"),
        calls={key:data.get(key) for key in ("ocr_live","ocr_live_attempts","ocr_failed_attempts",
            "semantic_live","semantic_live_attempts","semantic_failed_attempts","ocr_replay","semantic_replay")})
    return data,provenance


def compose(base_path,replacement_paths):
    base,base_provenance=read_component(base_path)
    if len(base["documents"])!=7:raise ValueError("Base must be one complete seven-document pack")
    documents=deepcopy(base["documents"])
    lookup={d["type_code"]:i for i,d in enumerate(documents)}
    origins={kind:base_provenance["sha256"] for kind in lookup}
    components=[base_provenance];replaced=set()
    for path in replacement_paths:
        run,provenance=read_component(path);components.append(provenance)
        for doc in run["documents"]:
            kind=doc["type_code"]
            if kind not in lookup or kind in replaced:raise ValueError("Replacement type is unknown or duplicated")
            original=documents[lookup[kind]]
            if any(doc.get(key)!=original.get(key) for key in ("source_filename","source_sha256")):
                raise ValueError("Replacement original differs from the base pack")
            documents[lookup[kind]]=deepcopy(doc);origins[kind]=provenance["sha256"];replaced.add(kind)
    if not replaced:raise ValueError("At least one replacement is required")
    return dict(documents=documents,implementation_sha256=None,implementation_changed_during_run=False,
        assembled_from_real_runs=True,assembly_schema_version=1,
        assembly_note="Offline assembly only. Whole documents retained; no new inference or gold injection. See each component's actual calls and parser fingerprint.",
        component_runs=components,document_origins=origins,
        offline=True,new_ocr_calls=0,new_semantic_calls=0)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",type=Path,required=True)
    parser.add_argument("--replacement",type=Path,action="append",required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    result=compose(args.base,args.replacement)
    # Raw business responses stay in an ignored runtime directory.
    backend=Path(__file__).resolve().parents[1]
    if not any(args.output.resolve().is_relative_to(backend/name) for name in ("parser_data","uploads")):
        raise ValueError("Output must remain under backend/parser_data or backend/uploads")
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open("x",encoding="utf-8") as stream:
        json.dump(result,stream,ensure_ascii=False,indent=2)
    print(json.dumps({"documents":len(result["documents"]),"component_runs":len(result["component_runs"]),
        "new_ocr_calls":0,"new_semantic_calls":0}))


if __name__=="__main__":main()
