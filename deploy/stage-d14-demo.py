"""Stage D14 and demo login as a complete immutable source/artifact set."""
from pathlib import Path
import json,tarfile,hashlib,subprocess,sys,shutil
def main():
 commit='354fe32a752d1c052165fb638cd854c8967ee3fa';base=Path('/opt/hbcn/light/staging')
 src=base/'preview-successor-354fe32a.tar.gz';built=base/'deep-built-354fe32a.tar.gz'
 assert hashlib.sha256(src.read_bytes()).hexdigest()=='e3f5bb7f6819543babc7de98ada7b2d4f913cc262f7deebe8a7c12dbad9c28c0'
 assert hashlib.sha256(built.read_bytes()).hexdigest()=='7bc1fe39bcd292462d90580e20f622c68baf45895771a8cc52dabf025e56302e'
 old=Path('/opt/hbcn/preview/current').resolve();assert old.name=='a806ced9564b8daa9a7be5232cf47ab706b574e6'
 root=old.parent/commit;assert not root.exists();root.mkdir()
 with tarfile.open(src) as t:t.extractall(root,filter='data')
 manifest=json.loads((root/'source-manifest.json').read_text());prior=json.loads((old/'source-manifest.json').read_text())
 assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==v['sha256'] for n,v in manifest['files'].items())
 for n in ['code/backend/requirements.txt','code/backend/requirements-assistant.txt','code/assistant-runtime/package.json','code/assistant-runtime/bun.lock']:
  assert manifest['files'][n]==prior['files'][n]
 (root/'.venvs').symlink_to(old/'.venvs',target_is_directory=True)
 (root/'code/assistant-runtime/node_modules').symlink_to(old/'code/assistant-runtime/node_modules',target_is_directory=True)
 with tarfile.open(built) as t:t.extractall(root,filter='data')
 for p in (root/'code/frontend/dist').rglob('*'):p.chmod(0o755 if p.is_dir() else 0o644)
 sys.path.insert(0,'/opt/hbcn/light/staging/deploy-script-fix')
 from release_contract import finalize_stage
 finalize_stage(root,Path('/var/lib/hbcn/preview'),commit,'preview')
 subprocess.run([str(root/'.venvs/backend/bin/python'),'-m','compileall','-q',str(root/'code/backend/app')],check=True,capture_output=True)
 meta=json.loads((root/'code/frontend/dist/release.json').read_text());meta['components'].update(rag='0b1d69be11e75e1a8163a4996c96334535cb3a62',personal_rag='100a06f8e48e8c2ba305e4b3c2a4d33ba1310378')
 (root/'code/frontend/dist/release.json').write_text(json.dumps(meta,indent=2))
 print(json.dumps({'stage':str(root),'source_files':len(manifest['files']),'backend_compile':True,'frontend_runtime_built':True,'activation':False}))
if __name__=='__main__':main()
