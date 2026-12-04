"""Enable the existing review configuration API with the pinned local OPA engine."""
import subprocess,json,hashlib,datetime,os
from pathlib import Path

def main():
 binary=Path('/opt/hbcn/light/tooling/opa-1.21.1')
 assert hashlib.sha256(binary.read_bytes()).hexdigest()=='668506eb17a2eaa1fce6cc0d1f42ef85125d4ac5bda5fc74d1152d0c77145031'
 version=subprocess.check_output([str(binary),'version'],text=True)
 assert version.startswith('Version: 1.21.1\n') and 'Platform: linux/amd64' in version
 config=Path('/etc/hbcn/light/native.env');raw=config.read_text();stat=config.stat()
 values={}
 for l in raw.splitlines():
  if '=' in l and not l.startswith('#'):k,v=l.split('=',1);values[k]=v.strip('"')
 assert values.get('P2_DOCUMENT_ENABLED')=='false' and values.get('P3_REVIEW_ENABLED')=='false'
 root=Path('/opt/hbcn/light/native-releases/l07-e1c6af48')
 code="import pg from 'pg';const p=new pg.Pool({connectionString:process.env.P1_WORKER_DATABASE_URL,connectionTimeoutMillis:5000});try{const r=await p.query(\"select count(*)::int n from business.work_items where state in ('pending','running')\");if(r.rows[0].n)throw Error('QUEUE_ACTIVE');console.log('idle')}finally{await p.end()}"
 p=subprocess.run(['/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node','--env-file='+str(config),'--input-type=module','-e',code],cwd=root,capture_output=True,timeout=20)
 assert p.returncode==0 and p.stdout.strip()==b'idle'
 backup=Path('/var/backups/hbcn-light')/(datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-review-config')
 backup.mkdir(mode=0o700);(backup/'native.env').write_text(raw);(backup/'native.env').chmod(0o600)
 keys={'P3_REVIEW_CONFIG_ENABLED':'true','P3_OPA_BINARY':str(binary)}
 body='\n'.join(l for l in raw.splitlines() if l.split('=',1)[0] not in keys)+'\n'+'\n'.join(k+'='+v for k,v in keys.items())+'\n'
 temp=config.with_name('native.env.pending');temp.write_text(body);temp.chmod(stat.st_mode & 0o777);os.chown(temp,stat.st_uid,stat.st_gid);os.replace(temp,config)
 for unit in ['hbcn-light-native-api','hbcn-light-native-worker']:subprocess.run(['systemctl','restart',unit],check=True,capture_output=True,timeout=60)
 print(json.dumps({'review_configuration_enabled':True,'P2_document_enabled':False,'P3_review_enabled':False,'opa_version':version.splitlines()[0],'opa_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'backup':str(backup)}))

if __name__=='__main__':main()
