#!/usr/bin/env python3
"""Package an immutable Git commit; never package a dirty workspace or data."""
import argparse
import fnmatch
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile

ROOT=Path(__file__).resolve().parents[2]
ROOTS=['code/backend','code/frontend','code/assistant-runtime','code/assistant-sdk','code/rag-service',
    'database/material/checklist_rules.json','database/material/field_source_context.json',
    'database/material/rule_risk_baseline.json','database/material/demo_commitment_templates.json',
    'docs/integration/第八套规则到网站finding映射-20261026.json']
REQUIRED=['code/backend/app/main.py','code/backend/requirements-assistant.txt',
    'code/frontend/package-lock.json','code/assistant-runtime/bun.lock',
    'code/assistant-sdk/pyproject.toml','code/rag-service/requirements.txt',*ROOTS[-5:]]
REQUIRED += [
    'code/backend/app/execution/migrate.py',
    'code/backend/app/rule_management/migrate.py',
    'code/backend/app/rule_management/models.py',
    'code/backend/app/rule_management/rule_sets.py',
    'code/backend/app/rule_management/data/team9.json',
    'code/backend/app/guarantee_export.py',
    'code/backend/app/assistant_field_writes.py',
    'code/backend/app/routers/review_history.py',
    'code/backend/app/routers/supporting_export.py',
]


def allowed(name):
    p=PurePosixPath(name)
    blocked={'node_modules','.venv','.venvs','__pycache__','.git','uploads','sample_pdfs',
        'parser_data','runs','cache','dist','ui-build','.pytest_cache','.mypy_cache'}
    if p.is_absolute() or '..' in p.parts or any(x in blocked for x in p.parts):return False
    if p.name=='.env' or p.name.startswith('.env.') and p.name!='.env.example':return False
    if p.name.endswith(('.db','.sqlite','.sqlite3','.pem','.key','.tsbuildinfo','.pyc')):return False
    if p.suffix.lower() in {'.pdf','.doc','.docx','.xls','.xlsx','.ppt','.pptx'}:return False
    if p.parts[:2]==('code','backend'):
        return len(p.parts)>2 and (p.parts[2]=='app' or p.parts[2] in {'assistant-skills','assistant_migrations','business_migrations'} or len(p.parts)==3 and (p.name.startswith('requirements') or p.suffix=='.ini'))
    if p.parts[:2]==('code','frontend'):
        return len(p.parts)>2 and p.parts[2] not in {'tests','test-results','playwright-report'}
    if p.parts[:2]==('code','assistant-runtime'):
        return len(p.parts)>2 and p.parts[2] in {'src','.opencode','package.json','bun.lock','tsconfig.json'}
    if p.parts[:2]==('code','assistant-sdk'):
        return len(p.parts)>2 and p.parts[2] not in {'tests','examples','build'} and not any(part.endswith('.egg-info') for part in p.parts)
    if p.parts[:2]==('code','rag-service'):
        return len(p.parts)>2 and (p.parts[2] in {'app','contracts','ui'} or len(p.parts)==3 and p.name.startswith('requirements'))
    return name in ROOTS[-5:]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit',required=True)
    parser.add_argument('--environment',choices=['develop','preview'],required=True)
    parser.add_argument('--output',required=True)
    args=parser.parse_args()
    assert re.fullmatch('[0-9a-f]{40}',args.commit),'Full commit SHA required'
    branch={'develop':'dev','preview':'main'}[args.environment]
    current=subprocess.check_output(['git','ls-remote','--heads','origin',branch],cwd=ROOT,text=True).split()[0]
    assert current==args.commit,'Remote source branch changed; review a new version before packaging'
    raw=subprocess.check_output(['git','archive','--format=tar',args.commit,*ROOTS],cwd=ROOT)
    selected={}
    with tarfile.open(fileobj=io.BytesIO(raw),mode='r:') as source:
        for member in source:
            if not member.isfile() or not allowed(member.name):continue
            selected[member.name]=source.extractfile(member).read()
    # git archive can apply core.autocrlf; preserve this template's exact Git blob.
    template='database/material/demo_commitment_templates.json'
    selected[template]=subprocess.check_output(['git','cat-file','blob',args.commit+':'+template],cwd=ROOT)
    assert all(name in selected for name in REQUIRED),'Required runtime asset absent from the selected commit'
    assert any(x.startswith('code/assistant-runtime/.opencode/skills/') for x in selected),'Runtime skills absent'
    assert any(x.startswith('code/backend/assistant-skills/') for x in selected),'Backend skills absent'
    output=Path(args.output)
    assert not output.exists(),'Never overwrite a release artifact'
    manifest={'commit':args.commit,'environment':args.environment,'source_branch':branch,
        'frontend_base':'/','application_accepted':False,'files':{
            name:{'sha256':hashlib.sha256(body).hexdigest(),'bytes':len(body)} for name,body in sorted(selected.items())}}
    with tarfile.open(output,'w:gz') as archive:
        for name,body in sorted(selected.items()):
            member=tarfile.TarInfo(name);member.mode=0o644;member.size=len(body);member.mtime=0
            archive.addfile(member,io.BytesIO(body))
        body=json.dumps(manifest,ensure_ascii=False,indent=2).encode()
        member=tarfile.TarInfo('source-manifest.json');member.mode=0o644;member.size=len(body)
        archive.addfile(member,io.BytesIO(body))
    with tarfile.open(output,'r:gz') as archive:
        packaged={member.name for member in archive.getmembers()}
        assert set(REQUIRED)<=packaged,'PACKAGED_RUNTIME_CLOSURE_INCOMPLETE'
        packaged_manifest=json.load(archive.extractfile('source-manifest.json'))
        for name in REQUIRED:
            assert hashlib.sha256(archive.extractfile(name).read()).hexdigest()==packaged_manifest['files'][name]['sha256'],'PACKAGED_REQUIRED_HASH_MISMATCH_'+name
    print(json.dumps({'artifact':str(output),'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),
        'bytes':output.stat().st_size,'file_count':len(selected),'commit':args.commit,'source_branch':branch}))


if __name__=='__main__':main()
