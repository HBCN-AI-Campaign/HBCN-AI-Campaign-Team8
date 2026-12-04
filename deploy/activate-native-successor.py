"""Activate an already verified native release only after its work queue is idle."""
import json,datetime,subprocess,os
from pathlib import Path

def main():
 root=Path('/opt/hbcn/light/native-releases/l07-e1c6af48')
 old=Path('/opt/hbcn/light/native-releases/l06-a320dc9')
 assert root.is_dir() and old.is_dir()
 node='/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node'
 code="import pg from 'pg';const p=new pg.Pool({connectionString:process.env.P1_WORKER_DATABASE_URL,connectionTimeoutMillis:5000});try{const r=await p.query(\"select count(*)::int n from business.work_items where state in ('pending','running')\");if(r.rows[0].n!==0)throw Error('QUEUE_ACTIVE');console.log('idle')}finally{await p.end()}"
 p=subprocess.run([node,'--env-file=/etc/hbcn/light/native.env','--input-type=module','-e',code],cwd=root,capture_output=True,timeout=20)
 assert p.returncode==0 and p.stdout.strip()==b'idle'
 units=['hbcn-light-native-api','hbcn-light-native-worker']
 paths={u:Path('/etc/systemd/system')/(u+'.service') for u in units}
 originals={u:p.read_bytes() for u,p in paths.items()}
 assert all(str(old).encode() in b for b in originals.values())
 stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
 backup=Path('/var/backups/hbcn-light')/(stamp+'-native-l07');backup.mkdir(mode=0o700)
 for u,b in originals.items():(backup/(u+'.service')).write_bytes(b)
 try:
  for u,p in paths.items():p.write_bytes(originals[u].replace(str(old).encode(),str(root).encode()))
  subprocess.run(['systemctl','daemon-reload'],check=True,capture_output=True)
  for u in units:subprocess.run(['systemctl','restart',u],check=True,capture_output=True,timeout=60)
  for u in units:subprocess.run(['systemctl','is-active','--quiet',u],check=True)
 except Exception:
  for u,p in paths.items():p.write_bytes(originals[u])
  subprocess.run(['systemctl','daemon-reload'],check=True,capture_output=True)
  for u in units:subprocess.run(['systemctl','restart',u],capture_output=True,timeout=60)
  raise
 print(json.dumps({'release':str(root),'source_commit':'e1c6af482bd8d5502c7baf8cb5eee867a73e9e83','backup':str(backup),'only_native_api_worker_restarted':True,'web_pending_portal_batch':True,'P2_P3_unchanged_off':True}))

if __name__=='__main__':main()
