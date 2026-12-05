"""Activate prepared L10 only after every pending/running work item is terminal."""
from pathlib import Path
import subprocess,json,datetime,os

def main():
 old='/opt/hbcn/light/native-releases/l09-bac610c7'
 new='/opt/hbcn/light/native-releases/l10-c71ade02'
 node='/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node'
 config=Path('/etc/hbcn/light/native.env')
 probe="""import pg from 'pg';const p=new pg.Pool({connectionString:process.env.P1_WORKER_DATABASE_URL,connectionTimeoutMillis:5000});try{const r=await p.query("select count(*)::int n from business.work_items where state in ('pending','running')");console.log(r.rows[0].n?'active':'idle')}catch(e){console.log('db_unavailable');process.exitCode=1}finally{await p.end()}"""
 check=subprocess.run([node,'--env-file='+str(config),'--input-type=module','-e',probe],cwd=new,capture_output=True,text=True,timeout=20)
 assert check.returncode==0 and check.stdout.strip()=='idle','QUEUE_NOT_IDLE'
 raw=config.read_text();stat=config.stat()
 before={}
 for line in raw.splitlines():
  if '=' in line and not line.startswith('#'):
   key,value=line.split('=',1)
   if key in ['P3_REVIEW_ENABLED','P3_REVIEW_ASSIST_ENABLED','P3_DOCUMENT_CLOUD_REQUESTS_PER_MINUTE','P3_DOCUMENT_CLOUD_TIMEOUT_MS']:before[key]=value
 changes={'P3_REVIEW_ENABLED':'true','P3_REVIEW_ASSIST_ENABLED':'true','P3_DOCUMENT_CLOUD_REQUESTS_PER_MINUTE':'12','P3_DOCUMENT_CLOUD_TIMEOUT_MS':'240000'}
 record={'at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'before':before,'after':changes,'previous_release':old,'release':new,'historical_unknown_calls_preserved':True}
 paths=[]
 for unit in ['hbcn-light-native-api','hbcn-light-native-worker']:
  p=Path('/etc/systemd/system/'+unit+'.service');body=p.read_text();assert old in body;paths.append((p,body))
 ledger=Path('/var/lib/hbcn/light/deploy/l10-activation.json');ledger.write_text(json.dumps(record,indent=2))
 body='\n'.join(line for line in raw.splitlines() if line.split('=',1)[0] not in changes)+'\n'+'\n'.join(k+'='+v for k,v in changes.items())+'\n'
 pending=config.with_name('native.env.l10-pending');pending.write_text(body);pending.chmod(stat.st_mode&0o777);os.chown(pending,stat.st_uid,stat.st_gid);os.replace(pending,config)
 for p,body in paths:p.write_text(body.replace(old,new))
 subprocess.run(['systemctl','daemon-reload'],check=True,capture_output=True)
 for unit in ['hbcn-light-native-worker','hbcn-light-native-api']:subprocess.run(['systemctl','restart',unit],check=True,capture_output=True,timeout=45)
 print(json.dumps(record))

if __name__=='__main__':
 try:main()
 except Exception as exc:print(json.dumps({'error_type':type(exc).__name__}));raise SystemExit(1)
