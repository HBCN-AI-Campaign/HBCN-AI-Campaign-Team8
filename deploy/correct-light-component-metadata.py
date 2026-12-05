"""Publish observed component identities only; no process or model operation."""
import json,subprocess,datetime
from pathlib import Path
root=Path('/opt/hbcn/light/portal-releases/abb57351')
for unit,expected in [('hbcn-light-native-api','/opt/hbcn/light/native-releases/l09-bac610c7'),('hbcn-light-native-worker','/opt/hbcn/light/native-releases/l09-bac610c7'),('hbcn-light-portal',str(root))]:
 assert subprocess.check_output(['systemctl','show',unit,'-p','WorkingDirectory','--value'],text=True).strip()==expected
pid=subprocess.check_output(['systemctl','show','hbcn-light-portal','-p','MainPID','--value'],text=True).strip()
env=dict(v.split('=',1) for v in Path('/proc/'+pid+'/environ').read_bytes().decode().split('\0') if '=' in v)
assert env['LIGHT_GUARANTEE_DIST_DIR']=='/opt/hbcn/light/releases/light-b05dc5f0/team9-standalone/apps/web/dist'\nassert (Path(env['LIGHT_GUARANTEE_DIST_DIR'])/'index.html').read_bytes()==Path('/opt/hbcn/light/native-releases/l07-e1c6af48/apps/web/dist/index.html').read_bytes()
path=root/'release.json'
data=json.loads(path.read_text()) if path.exists() else json.loads(Path('/opt/hbcn/light/current/light-portal/release.json').read_text())
record=Path('/var/lib/hbcn/light/deploy')/'light-metadata-before-20261205.json'
if not record.exists():record.write_text(json.dumps(data,indent=2)+'\n')
data.update({'observed_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'full_business_acceptance':False,'native_document_enabled':True,'native_source_commit':'bac610c7a9940740bf489515133d4728e4f73b62','native_artifact_sha256':'b3643404b9c6478277dbbc3a4480e8757b42dd506ddf7ca9a3afcc36d2859524'})
data['components']={'loan':'d13-9d06a1b4-full','portal':'abb57351','frontend_loan':'light-b05dc5f0','frontend_guarantee':'l07-e1c6af48','native_api':'l09-bac610c7','native_worker':'l09-bac610c7','runtime':'light-b05dc5f0'}
data['known_gaps']=['native L09 parsing in progress; business acceptance incomplete','native L07 Web active through retained portal path; business browser acceptance pending']
tmp=path.with_suffix('.json.tmp');tmp.write_text(json.dumps(data,indent=2)+'\n');tmp.chmod(0o644);tmp.replace(path)
print(json.dumps({'metadata':str(path),'components':data['components'],'service_restarts':0}))
