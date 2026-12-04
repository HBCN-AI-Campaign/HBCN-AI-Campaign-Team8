from pathlib import Path
import tarfile,hashlib,json,subprocess
def main():
 p=Path('/opt/hbcn/light/staging/native-11681627.tar.gz')
 assert hashlib.sha256(p.read_bytes()).hexdigest()=='1002c1e9dfc79052f6048c811d3a2556a827608c54a5973f386800c4a79c55ef'
 old=Path('/opt/hbcn/light/native-releases/l07-e1c6af48');root=old.parent/'l08-11681627';assert not root.exists()
 with tarfile.open(p) as t:
  m=json.load(t.extractfile('_successor_native_manifest.json'))
  assert m['source_commit']=='11681627fc5ffb05f7519dd7890036e7d43e4e31'
  subprocess.run(['cp','-al',str(old),str(root)],check=True)
  for n in t.getnames():
   assert not Path(n).is_absolute() and '..' not in Path(n).parts
   dest=root/n;dest.parent.mkdir(parents=True,exist_ok=True)
   if dest.exists():dest.unlink()
   dest.write_bytes(t.extractfile(n).read());dest.chmod(0o644)
 assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==x['sha256'] for n,x in m['files'].items())
 for entry in ['apps/api/dist/application.js','apps/worker/dist/application.js']:
  text=(root/entry).read_text()
  assert 'const base = provider === "azure-openai" ? loadIntakeConfig(env)' in text
  meta=json.loads((root/(entry+'.meta.json')).read_text())
  assert not any('node_modules/@hsbc/' in k or 'team9-adapt' in k for k in meta['inputs'])
 print(json.dumps({'stage':str(root),'files':len(m['files']),'actual_bailian_branch':True,'foreign_workspace_sources':0,'activated':False}))
if __name__=='__main__':main()
