"""Apply the prepared, case-scoped policy after rules and local NER are ready."""
from pathlib import Path
import json,datetime,subprocess,os,urllib.request
def env(path):
 v={}
 for l in Path(path).read_text().splitlines():
  if '=' in l and not l.startswith('#'):
   k,x=l.split('=',1)
   try:x=json.loads(x) if x.startswith('"') else x
   except Exception:pass
   v[k]=x
 return v
def main():
 with urllib.request.urlopen('http://127.0.0.1:18543/health',timeout=4) as r:assert r.status==200
 base=Path('/etc/hbcn/light/native.env');prepared=env('/etc/hbcn/light/model-prepared.env');current=env(base)
 assert prepared['P2_AUTOMATIC_PREPARSE']=='false' and prepared['P3_REVIEW_ENABLED']=='false'
 policy=json.loads(prepared['P3_DOCUMENT_EGRESS_POLICY_JSON']);assert policy['caseIds']==['653c2e7f-60c4-43d7-b70c-efb10f6c6c98'] and len(policy['documentIds'])==9
 root=Path('/opt/hbcn/light/native-releases/l07-e1c6af48');node='/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node'
 code="""import pg from 'pg';const p=new pg.Pool({connectionString:process.env.P1_WORKER_DATABASE_URL});try{const a=await p.query("select count(*)::int n from business.work_items where state in ('pending','running')");const c=await p.query("select configuration_release_id from business.cases where id='653c2e7f-60c4-43d7-b70c-efb10f6c6c98'");const l=await p.query("select count(*)::int n from business.document_model_calls where created_at>=date_trunc('day',now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'");if(a.rows[0].n||l.rows[0].n||c.rows[0].configuration_release_id!=='light_20261203_corporate')throw Error('NOT_READY');console.log('ready')}finally{await p.end()}"""
 p=subprocess.run([node,'--env-file='+str(base),'--input-type=module','-e',code],cwd=root,capture_output=True,timeout=30);assert p.returncode==0 and p.stdout.strip()==b'ready','POLICY_PREFLIGHT_FAILED'
 backup=Path('/var/backups/hbcn-light')/(datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-document-policy');backup.mkdir(mode=0o700)
 # Keep one protected rollback copy; do not include credentials in artifact or output.
 original=base.read_bytes();(backup/'native.env').write_bytes(original);(backup/'native.env').chmod(0o600)
 current.update(prepared);body='\n'.join(k+'='+str(v) for k,v in current.items())+'\n';stat=base.stat();temp=base.with_name('native.env.pending');temp.write_text(body);temp.chmod(stat.st_mode&0o777);os.chown(temp,stat.st_uid,stat.st_gid);os.replace(temp,base)
 for service in ['hbcn-light-native-api','hbcn-light-native-worker']:subprocess.run(['systemctl','restart',service],check=True,capture_output=True,timeout=60)
 print(json.dumps({'policy_active':True,'case':policy['caseIds'][0],'documents':len(policy['documentIds']),'automatic':False,'review':False,'model_calls':0,'backup':str(backup)}))
if __name__=='__main__':main()
