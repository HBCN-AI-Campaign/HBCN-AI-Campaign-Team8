"""Stage an exact native artifact without changing active services or data."""
import hashlib,json,subprocess,tarfile
from pathlib import Path

def main():
    archive=Path('/opt/hbcn/light/staging/native-e1c6af48.tar.gz')
    assert hashlib.sha256(archive.read_bytes()).hexdigest()=='3ac51e0b0b2b4e1bd950917cf84b3652e8152f1b51cea67f0da093618d5ec640'
    root=Path('/opt/hbcn/light/native-releases/l07-e1c6af48')
    previous=Path('/opt/hbcn/light/native-releases/l06-a320dc9')
    assert not root.exists()
    with tarfile.open(archive) as t:
        manifest=json.load(t.extractfile('_successor_native_manifest.json'))
        assert manifest['source_commit']=='e1c6af482bd8d5502c7baf8cb5eee867a73e9e83'
        assert set(t.getnames())==set(manifest['files'])|{'_successor_native_manifest.json'}
        for n,record in manifest['files'].items():
            assert not Path(n).is_absolute() and '..' not in Path(n).parts
            assert Path(n).name!='.env' and not Path(n).name.endswith(('.pem','.key'))
            assert hashlib.sha256(t.extractfile(n).read()).hexdigest()==record['sha256']
        subprocess.run(['cp','-al',str(previous),str(root)],check=True)
        for n in t.getnames():
            target=root/n;target.parent.mkdir(exist_ok=True,parents=True)
            if target.exists():target.unlink()  # Break the hard link before writing.
            target.write_bytes(t.extractfile(n).read());target.chmod(0o644)
    assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==r['sha256'] for n,r in manifest['files'].items())
    node='/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node'
    for entry in ['apps/api/dist/application.js','apps/worker/dist/application.js']:
        subprocess.run([node,'--check',entry],cwd=root,check=True,capture_output=True)
    print(json.dumps({'staged':str(root),'files_verified':len(manifest['files']),'source_commit':manifest['source_commit'],'services_changed':False}))

if __name__=='__main__':main()
