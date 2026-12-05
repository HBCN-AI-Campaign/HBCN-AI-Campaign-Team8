"""Enable the existing OPA review only in an idle native queue. No model calls."""
import datetime,hashlib,json,os,subprocess
from pathlib import Path

def main():
 root=Path('/opt/hbcn/light/native-releases/l09-bac610c7')
 node='/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node'
 config=Path('/etc/hbcn/light/native.env')
 raw=config.read_text();stat=config.stat()
 values={}
 for line in raw.splitlines():
  if '=' in line and not line.startswith('#'):
   key,value=line.split('=',1)
   values[key]=json.loads(value) if value.startswith('"') else value
 assert values.get('P3_REVIEW_CONFIG_ENABLED')=='true'
 assert values.get('P3_REVIEW_ENABLED') in (None,'false')
 assert values.get('P2_AUTOMATIC_PREPARSE')=='false'
 binary=Path(values['P3_OPA_BINARY'])
 assert hashlib.sha256(binary.read_bytes()).hexdigest()=='668506eb17a2eaa1fce6cc0d1f42ef85125d4ac5bda5fc74d1152d0c77145031'
 assert subprocess.check_output([str(binary),'version'],text=True).startswith('Version: 1.21.1\n')
 probe="""import pg from 'pg';import {loadReviewRuntime} from './packages/server/dist/modules/review/runtime.js';const r=loadReviewRuntime({...process.env,P3_REVIEW_ENABLED:'true'});const p=new pg.Pool({connectionString:process.env.P1_WORKER_DATABASE_URL});try{const q=await p.query("select count(*)::int n from business.work_items where state in ('pending','running')");if(q.rows[0].n||!r.review||!r.configuration)process.exitCode=2;else console.log('idle')}catch(e){console.log(JSON.stringify({error_type:e.name,code:e.code??null}));process.exitCode=1}finally{await p.end()}"""
 result=subprocess.run([node,'--env-file='+str(config),'--input-type=module','-e',probe],cwd=root,capture_output=True,text=True,timeout=30)
 assert result.returncode==0 and result.stdout.strip()=='idle','NATIVE_QUEUE_OR_RUNTIME_NOT_READY'
 record=Path('/var/lib/hbcn/light/deploy')/(datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-review-enable.json')
 record.write_text(json.dumps({'previous_review_flag':values.get('P3_REVIEW_ENABLED'),'new_review_flag':'true','release':str(root),'automatic_preparse':False,'opa_sha256':hashlib.sha256(binary.read_bytes()).hexdigest()},indent=2))
 body='\n'.join(line for line in raw.splitlines() if line.split('=',1)[0]!='P3_REVIEW_ENABLED')+'\nP3_REVIEW_ENABLED=true\n'
 pending=config.with_name('native.env.review-pending')
 pending.write_text(body);pending.chmod(stat.st_mode & 0o777);os.chown(pending,stat.st_uid,stat.st_gid);os.replace(pending,config)
 for unit in ['hbcn-light-native-api','hbcn-light-native-worker']:
  subprocess.run(['systemctl','restart',unit],check=True,capture_output=True,timeout=45)
 print(json.dumps({'review_enabled':True,'configuration_enabled':True,'automatic_preparse':False,'record':str(record),'model_calls':0}))

if __name__=='__main__':
 try:main()
 except Exception as exc:print(json.dumps({'error_type':type(exc).__name__}));raise SystemExit(1)
