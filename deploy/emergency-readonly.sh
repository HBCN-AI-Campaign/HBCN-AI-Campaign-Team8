#!/bin/sh
# Read-only ECS diagnostic. No model calls, restarts, credentials, or request bodies.
uptime
free -m
swapon --show --bytes --output NAME,SIZE,USED
for svc in ssh sshd hbcn-light-native-api hbcn-light-native-worker hbcn-light-ner; do
  systemctl show "$svc" -p Id -p ActiveState -p SubState -p MainPID -p MemoryCurrent 2>/dev/null
done
ss -Htan sport = :22 | awk '{n[$1]++} END {for (s in n) print "ssh_tcp_state",s,n[s]}'
python3 - <<'PY'
import subprocess,json,os
from pathlib import Path
code="""import pg from 'pg';const p=new pg.Pool({connectionString:process.env.P1_MIGRATION_DATABASE_URL,connectionTimeoutMillis:4000,statement_timeout:5000});try{await p.query('BEGIN READ ONLY');const q=await p.query(`select w.owner_id,w.kind,w.state,w.updated_at,w.lease_until,w.available_at,w.attempts,j.state job_state,j.completed_pages,j.total_pages from business.work_items w join business.document_jobs j on j.id=w.owner_id where w.state in ('pending','running')`);const c=await p.query(`select job_id,step_key,channel,state,error_diagnostic,created_at,completed_at from business.document_model_calls where job_id in('c07d3d89-e368-495e-a5d0-87de874e4238','7385cef2-2af5-4eec-a9a8-03c3935fe383') order by created_at desc limit 5`);const a=await p.query(`select distinct on(target_id) target_id,action,created_at from business.audit_events where target_id in('c07d3d89-e368-495e-a5d0-87de874e4238','7385cef2-2af5-4eec-a9a8-03c3935fe383') order by target_id,created_at desc`);console.log(JSON.stringify({at:new Date().toISOString(),work:q.rows,calls:c.rows,events:a.rows}));await p.query('ROLLBACK')}catch(e){console.log(JSON.stringify({error_type:e.name,code:e.code??null}))}finally{await p.end()}"""
try:
 p=subprocess.run(['/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node','--env-file=/etc/hbcn/light/native.env','--input-type=module','-e',code],cwd='/opt/hbcn/light/native-releases/l09-bac610c7',capture_output=True,text=True,timeout=15)
 print(p.stdout if p.stdout.startswith('{') else json.dumps({'db_exit':p.returncode}),flush=True)
except Exception as e:print(json.dumps({'error_type':type(e).__name__}),flush=True)
for unit in ['hbcn-light-native-worker','hbcn-light-ner']:
 print(subprocess.run(['systemctl','show',unit,'-p','MainPID','-p','CPUUsageNSec','-p','MemoryCurrent','-p','ActiveState'],capture_output=True,text=True).stdout,flush=True)
print(subprocess.run(['free','-m'],capture_output=True,text=True).stdout,flush=True)

PY
