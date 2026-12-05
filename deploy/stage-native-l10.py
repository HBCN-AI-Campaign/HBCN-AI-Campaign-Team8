from pathlib import Path
import tarfile,hashlib,json,subprocess
archive=Path('/opt/hbcn/light/staging/native-1d133cc7.tar.gz')
assert hashlib.sha256(archive.read_bytes()).hexdigest()=='1e3075bcfa1cc288321b9de027a60c8c3a918c7f2e28e0a00fef76d18ab6bb4a'
target=Path('/opt/hbcn/light/native-releases/l10-1d133cc7')
old=Path('/opt/hbcn/light/native-releases/l09-bac610c7')
assert not target.exists()
with tarfile.open(archive) as t:
 manifest=json.load(t.extractfile('_successor_native_manifest.json'))
 subprocess.run(['cp','-al',str(old),str(target)],check=True)
 for member in t.getmembers():
  assert member.isfile() and not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
  dest=target/member.name;dest.parent.mkdir(parents=True,exist_ok=True)
  if dest.exists():dest.unlink()
  dest.write_bytes(t.extractfile(member).read());dest.chmod(0o644)
assert all(hashlib.sha256((target/name).read_bytes()).hexdigest()==entry['sha256'] for name,entry in manifest['files'].items())
for file in ['apps/api/dist/application.js','apps/worker/dist/application.js']:
 meta=json.loads((target/(file+'.meta.json')).read_text())
 assert not any('node_modules/@hsbc/' in name or 'team9-adapt' in name for name in meta['inputs'])
 assert 'azure_output_not_json' in (target/file).read_text() and 'hosted_profile' in (target/file).read_text()
print(json.dumps({'staged':str(target),'files':len(manifest['files']),'source_commit':manifest['source_commit'],'services_restarted':0}))
