from pathlib import Path
import tarfile,hashlib,json,subprocess
archive=Path('/opt/hbcn/light/staging/native-c71ade02.tar.gz')
assert hashlib.sha256(archive.read_bytes()).hexdigest()=='5ad52aedeb73677c9a4129a5ab39c56d9bc85f5dfb2a78d67f8dbcc994752f85'
target=Path('/opt/hbcn/light/native-releases/l10-c71ade02')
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
