"""Activate the configured light portal and already built native web; no worker restart."""
from pathlib import Path
import tarfile,json,hashlib,subprocess,datetime
def main():
 package=Path('/opt/hbcn/light/staging/light-portal-abb57351.tar.gz')
 assert hashlib.sha256(package.read_bytes()).hexdigest()=='25d492ab8d44b70336ff3417624a4096e210bcac9383385331284f704ea82bbd'
 root=Path('/opt/hbcn/light/portal-releases/abb57351');assert not root.exists();root.mkdir(parents=True)
 with tarfile.open(package) as t:t.extractall(root,filter='data')
 m=json.loads((root/'portal-manifest.json').read_text());assert all(hashlib.sha256((root/n).read_bytes()).hexdigest()==v for n,v in m['files'].items())
 envpath=Path('/etc/hbcn/light/portal.env');raw=envpath.read_text();stat=envpath.stat()
 # Native Web comes from the verified L07 build, existing loan Web is retained.
 key='LIGHT_GUARANTEE_WEB_ROOT';lines=[l for l in raw.splitlines() if not l.startswith(key+'=')]
 lines.append(key+'=/opt/hbcn/light/native-releases/l07-e1c6af48/apps/web/dist')
 unit=Path('/etc/systemd/system/hbcn-light-portal.service');before=unit.read_text()
 old='/opt/hbcn/light/releases/light-b05dc5f0/light-portal'
 assert old in before
 backup=Path('/var/backups/hbcn-light')/(datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-portal-login');backup.mkdir(mode=0o700)
 (backup/'portal.env').write_text(raw);(backup/'portal.env').chmod(0o600);(backup/'portal.service').write_text(before)
 try:
  envpath.write_text('\n'.join(lines)+'\n');unit.write_text(before.replace(old,str(root)))
  subprocess.run(['systemctl','daemon-reload'],check=True,capture_output=True)
  subprocess.run(['systemctl','restart','hbcn-light-portal'],check=True,capture_output=True,timeout=60)
  subprocess.run(['systemctl','is-active','--quiet','hbcn-light-portal'],check=True)
 except Exception:
  envpath.write_text(raw);unit.write_text(before);subprocess.run(['systemctl','daemon-reload'],capture_output=True);subprocess.run(['systemctl','restart','hbcn-light-portal'],capture_output=True);raise
 print(json.dumps({'portal':str(root),'native_web':'l07-e1c6af48','loan_web':'retained','only_portal_restarted':True,'backup':str(backup)}))
if __name__=='__main__':main()
