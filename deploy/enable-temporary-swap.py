"""Bounded temporary swap for observed host pressure; no fstab/service changes."""
from pathlib import Path
import subprocess,shutil,json,os,datetime
path=Path('/var/lib/hbcn/deploy-emergency-swap-20261205')
assert not path.exists()
free=shutil.disk_usage(path.parent).free
assert free>5*1024**3
before=subprocess.check_output(['free','-m'],text=True)
active=subprocess.check_output(['swapon','--show','--noheadings'],text=True)
assert not active.strip(),'existing swap must be evaluated first'
subprocess.run(['fallocate','-l','2G',str(path)],check=True,capture_output=True)
path.chmod(0o600)
subprocess.run(['mkswap',str(path)],check=True,capture_output=True)
subprocess.run(['swapon',str(path)],check=True,capture_output=True)
record=Path('/var/lib/hbcn/light/deploy/emergency-swap-20261205.json')
data={'path':str(path),'bytes':path.stat().st_size,'mode':oct(path.stat().st_mode&0o777),'created_at':datetime.datetime.now(datetime.timezone.utc).isoformat(),'fstab_changed':False,'service_restarts':0,'recovery':'Only swapoff and remove after available memory can absorb used swap with headroom; never force under pressure.','free_before':before,'free_after':subprocess.check_output(['free','-m'],text=True)}
record.write_text(json.dumps(data,indent=2)+'\n');record.chmod(0o644)
print(json.dumps(data))
