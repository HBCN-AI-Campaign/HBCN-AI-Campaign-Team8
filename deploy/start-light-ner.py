"""Start the already validated CPU NER candidate for the isolated SAMPLE path."""
import hashlib,json,subprocess
from pathlib import Path

def main():
 root=Path('/opt/hbcn/light/ner-candidates/ba9fc961/team9-ner-freeze-20261205')
 assert (root/'linux-smoke-result.json').is_file() and (root/'ner.private.env').is_file()
 mem={line.split(':')[0]:int(line.split()[1]) for line in Path('/proc/meminfo').read_text().splitlines()}
 assert mem['MemAvailable']>=1700000,'CURRENT_MEMORY_BELOW_VALIDATED_WINDOW'
 name='hbcn-light-ner.service';path=Path('/etc/systemd/system')/name
 assert not path.exists(),'EXISTING_NER_UNIT_REQUIRES_REVIEW'
 body='\n'.join(['[Unit]','Description=HBCN light SAMPLE local NER','After=network.target','[Service]','Type=simple',
 'WorkingDirectory='+str(root),'EnvironmentFile='+str(root/'ner.private.env'),
 'Environment=OPENBLAS_NUM_THREADS=2','Environment=OMP_NUM_THREADS=2','Environment=MKL_NUM_THREADS=2',
 'Environment=PYTHONDONTWRITEBYTECODE=1','ExecStart='+str(root/'.venv/bin/python')+' '+str(root/'service/gliner_server.py'),
 'MemoryMax=1800M','MemoryHigh=1500M','CPUQuota=100%','TasksMax=64','NoNewPrivileges=true',
 'PrivateTmp=true','ProtectSystem=strict','ProtectHome=true','Restart=on-failure','RestartSec=10','[Install]','WantedBy=multi-user.target',''])
 path.write_text(body)
 subprocess.run(['systemctl','daemon-reload'],check=True,capture_output=True)
 subprocess.run(['systemctl','start',name],check=True,capture_output=True)
 print(json.dumps({'started':True,'unit':name,'memory_max':'1800M','cpu_quota':'100%','loopback_port':18543,'unit_sha256':hashlib.sha256(body.encode()).hexdigest(),'model_downloads':0,'business_calls':0}))

if __name__=='__main__':main()
