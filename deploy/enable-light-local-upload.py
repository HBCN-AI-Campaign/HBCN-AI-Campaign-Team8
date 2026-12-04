"""Enable existing isolated local object transport, leaving AI parsing disabled."""
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess

def main():
    config = Path('/etc/hbcn/light/native.env')
    raw = config.read_bytes()
    values = {}
    for line in raw.decode().splitlines():
        if '=' in line and not line.startswith('#'):
            key, value = line.split('=', 1)
            values[key] = json.loads(value) if value.startswith('"') else value
    assert values['P1_MODE'] == 'local'
    root = Path(values['P1_LOCAL_OBJECT_ROOT']).resolve(strict=True)
    assert root == Path('/var/lib/hbcn/light/objects')
    assert len(values.get('P1_LOCAL_OBJECT_SECRET', '')) >= 32
    native = Path('/opt/hbcn/light/native-releases/l06-a320dc9')
    code = "import pg from 'pg'; const p=new pg.Pool({connectionString:process.env.P1_DATABASE_URL,connectionTimeoutMillis:5000});try{const r=await p.query(\"select count(*)::int n from business.work_items where state in ('pending','running')\");if(r.rows[0].n!==0)throw Error('QUEUE_NOT_IDLE');console.log('idle')}finally{await p.end()}"
    node = '/opt/hbcn/light/tooling/node-v24.22.1-linux-x64/bin/node'
    checked = subprocess.run([node,'--env-file='+str(config),'--input-type=module','-e',code],cwd=native,capture_output=True,timeout=20)
    assert checked.returncode == 0 and checked.stdout.strip() == b'idle', 'QUEUE_CHECK_FAILED'
    writable = subprocess.run(['runuser','-u','hbcn-light','--','test','-w',str(root)],capture_output=True)
    assert writable.returncode == 0, 'OBJECT_ROOT_NOT_WRITABLE'
    overrides = {'P1_OSS_BUCKET':'hbcn-light-local', 'P2_DOCUMENT_ENABLED':'false',
                 'P2_AUTOMATIC_PREPARSE':'false','P3_DOCUMENT_CLOUD_ENABLED':'false',
                 'P3_DOCUMENT_POLICY_REUSE_ENABLED':'false','P3_CLOUD_MODE':'off',
                 'P3_REVIEW_ENABLED':'false','P3_LOCAL_INTAKE_ENABLED':'false'}
    # P1_OSS_BUCKET is only the existing enabled flag in local mode. No OSS client is selected.
    lines = [line for line in raw.decode().splitlines() if line.split('=',1)[0] not in overrides]
    updated = ('\n'.join(lines)+'\n'+'\n'.join(k+'='+v for k,v in overrides.items())+'\n').encode()
    stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup=Path('/var/backups/hbcn-light')/(stamp+'-local-upload');backup.mkdir(mode=0o700)
    (backup/'native.env').write_bytes(raw);(backup/'native.env').chmod(0o600)
    stat=config.stat();tmp=config.with_suffix('.env.pending')
    with tmp.open('xb') as f:f.write(updated)
    os.chmod(tmp,stat.st_mode & 0o777);os.chown(tmp,stat.st_uid,stat.st_gid);os.replace(tmp,config)
    try:
        for service in ['hbcn-light-native-api','hbcn-light-native-worker']:
            subprocess.run(['systemctl','restart',service],check=True,timeout=60,capture_output=True)
        assert all(subprocess.run(['systemctl','is-active','--quiet',s]).returncode==0 for s in ['hbcn-light-native-api','hbcn-light-native-worker'])
    except Exception:
        config.write_bytes(raw)
        for service in ['hbcn-light-native-api','hbcn-light-native-worker']:
            subprocess.run(['systemctl','restart',service],capture_output=True,timeout=60)
        raise
    print(json.dumps({'local_upload_enabled':True,'storage':'existing local object store','logical_bucket':'hbcn-light-local',
        'ai_parsing_enabled':False,'backup':str(backup),'config_sha256':hashlib.sha256(updated).hexdigest(),'credentials_printed':False}))

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print(json.dumps({'completed':False,'error_type':type(exc).__name__,'reason':str(exc) if isinstance(exc,AssertionError) else 'private details omitted'}))
        raise SystemExit(1)
