from pathlib import Path
import subprocess,json
print(subprocess.run(['free','-m'],capture_output=True,text=True).stdout)
print(subprocess.run(['df','-h','/var/lib/hbcn'],capture_output=True,text=True).stdout)
print(subprocess.run(['pg_isready','-h','127.0.0.1','-p','15432','-d','hsbc_light'],capture_output=True,text=True).stdout)
code="""import pg from 'pg';const p=new pg.Pool({connectionString:process.env.P1_MIGRATION_DATABASE_URL,connectionTimeoutMillis:5000});try{const r=await p.query("select current_database(),count(*) filter(where state='active')::int active,count(*) filter(where wait_event_type='Lock')::int lock_waits,count(*)::int connections from pg_stat_activity where datname=current_database()");console.log(JSON.stringify({db:r.rows[0]}))}catch(e){console.log(JSON.stringify({error_type:e.name,code:e.code??null}))}finally{await p.end()}"""
p=subprocess.run(['/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node','--env-file=/etc/hbcn/light/native.env','--input-type=module','-e',code],cwd='/opt/hbcn/light/native-releases/l09-bac610c7',capture_output=True,text=True,timeout=20)
print(p.stdout if p.stdout.startswith('{') else json.dumps({'exit_code':p.returncode}))
