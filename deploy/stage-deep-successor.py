"""Stage verified source and frontend artifacts; reuse only unchanged runtime dependencies."""
from pathlib import Path
import json,tarfile,hashlib,subprocess,sys,shutil

def main():
 commit='a806ced9564b8daa9a7be5232cf47ab706b574e6'
 src=Path('/opt/hbcn/light/staging/preview-successor-a806ced9.tar.gz')
 dist=Path('/opt/hbcn/light/staging/deep-dist-a806ced9.tar.gz')
 assert hashlib.sha256(src.read_bytes()).hexdigest()=='9fb2f54d8e8909a1ad6abc98581021e488add9b1a97ec63b023e19ad742b053d'
 assert hashlib.sha256(dist.read_bytes()).hexdigest()=='0ad678c60e4f9b2179abd26585c490b8a22dfd66698af1d424d1bc3598a0ef79'
 old=Path('/opt/hbcn/preview/current').resolve();assert old.name=='f034a8b2c7a7084a82697741cc782179bfc35d19'
 root=old.parent/commit;assert not root.exists();root.mkdir()
 with tarfile.open(src) as t:t.extractall(root,filter='data')
 manifest=json.loads((root/'source-manifest.json').read_text());prior=json.loads((old/'source-manifest.json').read_text())
 assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==v['sha256'] for n,v in manifest['files'].items())
 for prefix in ['code/assistant-runtime/','code/rag-service/']:
  assert {k:v for k,v in manifest['files'].items() if k.startswith(prefix)}=={k:v for k,v in prior['files'].items() if k.startswith(prefix)}
 for n in ['code/backend/requirements.txt','code/backend/requirements-assistant.txt']:
  assert manifest['files'][n]==prior['files'][n]
 (root/'.venvs').symlink_to(old/'.venvs',target_is_directory=True)
 shutil.copytree(old/'code/assistant-runtime/dist',root/'code/assistant-runtime/dist')
 (root/'code/assistant-runtime/node_modules').symlink_to(old/'code/assistant-runtime/node_modules',target_is_directory=True)
 frontend=root/'code/frontend/dist';frontend.mkdir()
 with tarfile.open(dist) as t:t.extractall(frontend,filter='data')
 sys.path.insert(0,'/opt/hbcn/light/staging/deploy-script-fix')
 from release_contract import finalize_stage
 finalize_stage(root,Path('/var/lib/hbcn/preview'),commit,'preview')
 subprocess.run([str(root/'.venvs/backend/bin/python'),'-m','compileall','-q',str(root/'code/backend/app')],check=True,capture_output=True)
 # Accurate component metadata: runtime/RAG processes and artifacts are retained.
 meta=json.loads((frontend/'release.json').read_text());meta['components'].update(runtime='0b1d69be11e75e1a8163a4996c96334535cb3a62',rag='0b1d69be11e75e1a8163a4996c96334535cb3a62',personal_rag='100a06f8e48e8c2ba305e4b3c2a4d33ba1310378')
 (frontend/'release.json').write_text(json.dumps(meta,indent=2))
 print(json.dumps({'stage':str(root),'files_verified':len(manifest['files']),'frontend_built':True,'activated':False}))

if __name__=='__main__':main()
