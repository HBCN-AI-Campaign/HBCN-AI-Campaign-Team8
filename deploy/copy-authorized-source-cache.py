from pathlib import Path
import json,hashlib,shutil,os,pwd,subprocess
src=Path('/var/lib/hbcn/preview/cache/parser-results');dst=Path('/var/lib/hbcn/light/source-cache');dst.mkdir(mode=0o750,exist_ok=True)
hashes=set(json.loads(Path('/var/lib/hbcn/light/deploy/qa-native-source-hashes.json').read_text()));copied=[]
for p in src.rglob('*.json'):
 try:
  v=json.loads(p.read_text());h=v.get('digest') or v.get('source_sha256') or (v.get('document') or {}).get('source_sha256')
  if h not in hashes:continue
  q=dst/p.relative_to(src);q.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,q);copied.append({'path':str(q.relative_to(dst)),'sha256':hashlib.sha256(q.read_bytes()).hexdigest()})
 except (ValueError,AttributeError):continue
acct=pwd.getpwnam('hbcn-light')
for p in [dst,*dst.rglob('*')]:os.chown(p,acct.pw_uid,acct.pw_gid);p.chmod(0o750 if p.is_dir() else 0o640)
env=Path('/etc/hbcn/light/loan.env');lines=env.read_text().splitlines();env.write_text('\n'.join(l for l in lines if not l.startswith('LIGHT_SOURCE_CACHE_DIRS='))+'\nLIGHT_SOURCE_CACHE_DIRS=/var/lib/hbcn/light/source-cache\n')
subprocess.run(['systemctl','restart','hbcn-light-loan-api'],check=True,capture_output=True)
print(json.dumps({'copied_files':len(copied),'authorized_source_hashes':len(hashes),'directory':str(dst),'preview_permissions_unchanged':True,'model_calls':0}))
