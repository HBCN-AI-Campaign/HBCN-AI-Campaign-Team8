"""Activate verified native Web assets without restarting any running service."""
import datetime,hashlib,json,os,shutil
from pathlib import Path

def main():
 base=Path('/opt/hbcn/light/releases/light-b05dc5f0/team9-standalone/apps/web')
 current=base/'dist'
 source=Path('/opt/hbcn/light/native-releases/l07-e1c6af48/apps/web/dist')
 assert not current.is_symlink() and current.is_dir()
 assert hashlib.sha256((source/'index.html').read_bytes()).hexdigest()=='f85673a10fed4629099d473a32f87141b2a9e81ed1d8714ad235ebb0d1cf6087'
 stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
 target=base/('dist-l07-'+stamp)
 shutil.copytree(source,target)
 # Retain old immutable hashed assets for open browser tabs.
 for old in (current/'assets').rglob('*'):
  if old.is_file():
   new=target/'assets'/old.relative_to(current/'assets')
   if not new.exists():new.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(old,new)
 assert all(hashlib.sha256((target/p.relative_to(source)).read_bytes()).digest()==hashlib.sha256(p.read_bytes()).digest() for p in source.rglob('*') if p.is_file())
 backup=base/('dist-before-l07-'+stamp)
 pending=base/('dist-link-'+stamp)
 pending.symlink_to(target,target_is_directory=True)
 current.rename(backup)
 try:os.replace(pending,current)
 except BaseException:backup.rename(current);raise
 record=Path('/var/lib/hbcn/light/deploy')/('native-web-'+stamp+'.json')
 record.write_text(json.dumps({'source':str(source),'target':str(target),'previous':str(backup),'index_sha256':hashlib.sha256((current/'index.html').read_bytes()).hexdigest(),'service_restarts':0},indent=2))
 print(record.read_text())

if __name__=='__main__':
 try:main()
 except Exception as exc:print(json.dumps({'error_type':type(exc).__name__}));raise SystemExit(1)
