import subprocess,json
from pathlib import Path
root='/opt/hbcn/light/native-releases/l09-bac610c7'
ids=['2c89392d-0d4b-49df-bbd6-86d799f1e8c3','98e204b2-1f7a-46bb-901b-1bb1fda61147','7aca8acf-b785-47aa-8100-4b7fe9daa605','50a51760-cf8b-4e3f-bbd7-5f18ef64dda7','58868562-c750-4f3c-b649-c506fee01b3f','c3a672bf-ffb6-4063-be3f-a23b465715c2','7385cef2-2af5-4eec-a9a8-03c3935fe383','c07d3d89-e368-495e-a5d0-87de874e4238','f8755599-d967-4543-881a-365c7e392d87']
code="""import pg from 'pg';const ids=IDS;const p=new pg.Pool({connectionString:process.env.P1_MIGRATION_DATABASE_URL||process.env.P1_WORKER_DATABASE_URL});try{await p.query('BEGIN READ ONLY');const jobs=await p.query(`select j.id,j.state,j.error_code,j.completed_pages,j.total_pages,j.validity,j.configuration_release_id,(select count(*)::int from business.document_pages p where p.job_id=j.id) stored_pages,(select count(*)::int from business.audit_events a where a.target_id=j.id::text and a.action='document.source_ocr_reused') reused_pages from business.document_jobs j where j.id=any($1::uuid[]) order by j.created_at`,[ids]);const reuse=await p.query(`select target_id,details->>'sourceVersion' source_version,details->>'geometryLevel' geometry,count(*)::int pages from business.audit_events where target_id=any($1::text[]) and action='document.source_ocr_reused' group by 1,2,3`,[ids]);const calls=await p.query(`select job_id,channel,model,state,error_code,count(*)::int calls from business.document_model_calls where job_id=any($1::uuid[]) group by 1,2,3,4,5`,[ids]);const work=await p.query(`select owner_type,kind,state,count(*)::int n from business.work_items where state in ('pending','running') group by 1,2,3`);console.log(JSON.stringify({at:new Date().toISOString(),jobs:jobs.rows,reuse:reuse.rows,calls:calls.rows,active:work.rows}));await p.query('ROLLBACK')}catch(e){console.log(JSON.stringify({error_type:e.name,code:e.code??null}));process.exitCode=1}finally{await p.end()}""".replace('IDS',json.dumps(ids))
try:
 p=subprocess.run(['/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node','--env-file=/etc/hbcn/light/native.env','--input-type=module','-e',code],cwd=root,capture_output=True,text=True,timeout=35)
 if p.returncode==0:
  result=json.loads(p.stdout)
  out=Path('/var/lib/hbcn/light/deploy/l09-observe-latest.json')
  out.write_text(json.dumps(result,indent=2))
  print(json.dumps(result))
 else: print(json.dumps({'exit_code':p.returncode,'safe_output':json.loads(p.stdout) if p.stdout.startswith('{') else None}))
except Exception as e: print(json.dumps({'error_type':type(e).__name__}))
