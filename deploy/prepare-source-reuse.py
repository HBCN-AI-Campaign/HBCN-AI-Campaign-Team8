from pathlib import Path
import secrets,subprocess,json,os
loan=Path('/etc/hbcn/light/loan.env');native=Path('/etc/hbcn/light/native.env');token=secrets.token_urlsafe(40)
def update(p,new):
 text=p.read_text();p.write_text('\n'.join(l for l in text.splitlines() if l.split('=',1)[0] not in new)+'\n'+'\n'.join(k+'='+json.dumps(v) for k,v in new.items())+'\n')
update(loan,{'LIGHT_SOURCE_REUSE_TOKEN':token,'LIGHT_SOURCE_CACHE_DIRS':'/var/lib/hbcn/preview/cache/parser-results'})
update(native,{'LIGHT_SOURCE_REUSE_URL':'http://127.0.0.1:18331/api/internal/light-source/reuse','LIGHT_SOURCE_REUSE_TOKEN':token})
subprocess.run(['systemctl','restart','hbcn-light-loan-api'],check=True,capture_output=True)
print(json.dumps({'loan_source_route_configured':True,'cache_root':'preview immutable OCR source','native_config_prepared':True,'native_restarted':False,'credentials_printed':False}))
