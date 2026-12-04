"""Activate a staged preview SHA; preserve current/drop-ins and rollback on failure."""
import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import urllib.request

from release_contract import atomic_write, inspect_release


def load_env(path):
    result = {}
    for line in path.read_text().splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            result[key] = json.loads(value) if value.startswith('"') else value
    return result


def run(command, **kwargs):
    result = subprocess.run(command, capture_output=True, text=True, **kwargs)
    assert result.returncode == 0, 'COMMAND_FAILED_' + Path(command[0]).name
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--commit', required=True)
    parser.add_argument('--backend-only', action='store_true', help='Switch only API and worker for a backend-only delta')
    parser.add_argument('--backend-runtime', action='store_true', help='Switch API, worker and assistant runtime while retaining RAG')
    parser.add_argument('--preflight-only', action='store_true', help='Validate staged files without migration or service changes')
    args = parser.parse_args()
    assert os.geteuid() == 0, 'ROOT_REQUIRED'
    os.umask(0o077)
    lock = open('/run/lock/hbcn-preview-release.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    base, data = Path('/opt/hbcn/preview'), Path('/var/lib/hbcn/preview')
    release = base / 'releases' / args.commit
    manifest = inspect_release(release, data, args.commit, 'preview')
    for name, record in manifest['files'].items():
        assert hashlib.sha256((release / name).read_bytes()).hexdigest() == record['sha256'], 'SOURCE_HASH_MISMATCH'
    if args.preflight_only:
        print(json.dumps({'commit': args.commit, 'stage_contract': 'valid', 'source_files_verified': len(manifest['files']), 'activation': False}))
        return
    current = base / 'current'
    assert current.is_symlink(), 'CURRENT_NOT_SYMLINK'
    previous = current.resolve(strict=True)
    assert previous.parent == base / 'releases' and previous != release, 'CURRENT_RELEASE_INVALID'
    config = Path('/etc/hbcn/preview')
    backend, runtime, rag = (load_env(config / (name + '.env')) for name in ['backend', 'runtime', 'rag'])
    assert backend.get('BUSINESS_DATABASE_SCHEMA') == 'hbcn_business_preview', 'DATABASE_ENVIRONMENT_MISMATCH'
    env = {**os.environ, **backend, 'PYTHONDONTWRITEBYTECODE': '1', 'HOME': str(data / 'runtime'),
           'PATH': '/opt/hbcn/tooling:/usr/local/bin:/usr/bin:/bin'}
    interpreter = str(release / '.venvs/backend/bin/python')
    probe = '''import json
from sqlalchemy import text
from app.database import engine
with engine.connect() as c:
 c.execute(text('SET TRANSACTION READ ONLY'))
 assert c.execute(text('select current_schema()')).scalar_one() == 'hbcn_business_preview'
 counts={}
 for name in ['review_tasks','users','documents','rule_management_sets','rule_management_heads','rule_management_revisions']:
  if c.execute(text('select to_regclass(:name)'), {'name':name}).scalar_one() is not None:
   counts[name]=c.execute(text('select count(*) from "'+name+'"')).scalar_one()
 print(json.dumps(counts))
'''
    def counts():
        return json.loads(run([interpreter, '-c', probe], cwd=release / 'code/backend', env=env, timeout=90).stdout)
    queue_probe = "from app.database import engine\nfrom sqlalchemy import text\nwith engine.connect() as c:\n print(c.execute(text(\"select count(*) from procrastinate_jobs where status in ('todo','doing')\")).scalar_one())"
    assert int(run([interpreter, '-c', queue_probe], cwd=release / 'code/backend', env=env, timeout=60).stdout.strip()) == 0, 'QUEUE_NOT_IDLE'
    components = {'api': ('backend', interpreter + ' -m uvicorn app.main:app --host 127.0.0.1 --port 18302 --workers 1 --no-access-log'),
                  'worker': ('backend', interpreter + ' -m app.execution.worker'),
                  'runtime': ('assistant-runtime', '/opt/hbcn/tooling/bun run dist/index.js'),
                  'rag': ('rag-service', str(release / '.venvs/rag-service/bin/python') + ' -m uvicorn app.main:app --host 127.0.0.1 --port 18322 --workers 1 --no-access-log')}
    if args.backend_only:
        components = {name: value for name, value in components.items() if name in {'api', 'worker'}}
    elif args.backend_runtime:
        components = {name: value for name, value in components.items() if name in {'api', 'worker', 'runtime'}}
    units = ['hbcn-' + name + '@preview.service' for name in components]
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = Path('/var/backups/hbcn-preview') / (stamp + '-activation-' + args.commit[:12])
    backup.mkdir(mode=0o700)
    dropins = {unit: Path('/etc/systemd/system') / (unit + '.d') / 'release.conf' for unit in units}
    saved = {unit: path.read_bytes() if path.exists() else None for unit, path in dropins.items()}
    states = {unit: subprocess.run(['systemctl', 'is-active', unit], capture_output=True, text=True, timeout=20).stdout.strip() for unit in units}
    for unit, body in saved.items():
        if body is not None:
            (backup / (unit + '.release.conf')).write_bytes(body)
    receipt = {'commit': args.commit, 'old_current': str(previous), 'old_link': os.readlink(current),
               'service_states_before': states, 'dropin_existed': {unit: body is not None for unit, body in saved.items()},
               'counts_before': counts(), 'phase': 'prepared', 'backup': str(backup)}
    def save():
        atomic_write(backup / 'activation.json', json.dumps(receipt, indent=2) + '\n', 0o600)
    save()
    mutated = False
    try:
        # Original migration is preserved, exit status and actual counts are captured before switch.
        migration = run([interpreter, '-m', 'app.rule_management.migrate'], cwd=release / 'code/backend', env=env, timeout=600)
        (backup / 'migration.log').write_text(migration.stdout + migration.stderr)
        receipt['migration_exit'] = migration.returncode
        receipt['counts_after_migration'] = counts()
        assert all(name in receipt['counts_after_migration'] for name in ['rule_management_sets', 'rule_management_heads', 'rule_management_revisions']), 'RULE_MIGRATION_TABLES_MISSING'
        for table in ['review_tasks', 'users', 'documents']:
            if table in receipt['counts_before']:
                assert receipt['counts_after_migration'][table] == receipt['counts_before'][table], 'BUSINESS_COUNT_CHANGED_' + table
        # Recheck after migration, immediately before mutating active release/configuration.
        inspect_release(release, data, args.commit, 'preview')
        receipt['phase'] = 'switching'
        save()
        mutated = True
        for unit in units:
            run(['systemctl', 'stop', unit], timeout=240)
        for name, (folder, command) in components.items():
            unit = 'hbcn-' + name + '@preview.service'
            dropins[unit].parent.mkdir(mode=0o755, exist_ok=True)
            atomic_write(dropins[unit], '[Service]\nWorkingDirectory=' + str(release / 'code' / folder) + '\nExecStart=\nExecStart=/usr/bin/env ' + command + '\n')
        run(['systemctl', 'daemon-reload'], timeout=30)
        next_link = base / ('current-next-' + args.commit)
        assert not next_link.exists() and not next_link.is_symlink(), 'TEMP_LINK_ALREADY_EXISTS'
        next_link.symlink_to(release, target_is_directory=True)
        os.replace(next_link, current)
        for name in ['runtime', 'rag', 'api', 'worker']:
            if name not in components:
                continue
            run(['systemctl', 'start', 'hbcn-' + name + '@preview.service'], timeout=240)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for url, token in [('http://127.0.0.1:18312/readyz', runtime.get('ASSISTANT_RUNTIME_TOKEN')),
                           ('http://127.0.0.1:18322/api/v1/ready', rag.get('SERVICE_TOKEN')),
                           ('http://127.0.0.1:18302/api/health', None)]:
            for _ in range(60):
                try:
                    req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + token} if token else {})
                    with opener.open(req, timeout=5) as response:
                        if response.status == 200:
                            break
                except Exception:
                    time.sleep(2)
            else:
                raise RuntimeError('READINESS_FAILED_' + url.rsplit('/', 1)[-1])
        for unit in units:
            assert run(['systemctl', 'is-active', unit], timeout=20).stdout.strip() == 'active', 'UNIT_NOT_ACTIVE'
        receipt.update(phase='services_ready', current=str(current.resolve()), counts_after=counts())
        save()
        print(json.dumps(receipt, indent=2))
    except Exception as error:
        receipt.update(phase='failed_before_switch', error_type=type(error).__name__)
        if mutated:
            for unit in units:
                subprocess.run(['systemctl', 'stop', unit], capture_output=True, timeout=240)
            for unit, path in dropins.items():
                if saved[unit] is None:
                    path.unlink(missing_ok=True)
                else:
                    atomic_write(path, saved[unit].decode())
            rollback_link = base / ('current-rollback-' + args.commit)
            rollback_link.symlink_to(previous, target_is_directory=True)
            os.replace(rollback_link, current)
            run(['systemctl', 'daemon-reload'], timeout=30)
            for unit in units:
                if states[unit] == 'active':
                    run(['systemctl', 'start', unit], timeout=240)
            receipt.update(phase='rolled_back', current=str(current.resolve()))
        save()
        raise


if __name__ == '__main__':
    main()

