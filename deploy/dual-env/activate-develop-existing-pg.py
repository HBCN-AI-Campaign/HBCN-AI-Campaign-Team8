#!/usr/bin/env python3
"""Data-preserving develop release activation for the existing PG deployment."""
import argparse
import datetime as dt
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request

BASE = Path('/opt/hbcn/develop')
DATA = Path('/var/lib/hbcn/develop')
CONFIG = Path('/etc/hbcn/develop')
SYSTEMD = Path('/etc/systemd/system')
UNITS = ['hbcn-api@develop.service', 'hbcn-worker@develop.service',
         'hbcn-runtime@develop.service', 'hbcn-rag@develop.service',
         'hbcn-rag-personal@develop.service']


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def load_env(path):
    result = {}
    for line in path.read_text().splitlines():
        if '=' not in line or line.lstrip().startswith('#'):
            continue
        key, value = line.split('=', 1)
        result[key] = json.loads(value) if value.startswith('"') else value
    return result


def check_guard(path, commit):
    guard = json.loads(path.read_text())
    age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(
        guard['checked_at_utc'].replace('Z', '+00:00'))).total_seconds()
    assert 0 <= age <= 900, 'LIVE_DEV_CHECK_TOO_OLD'
    assert guard.get('ref') == 'refs/heads/dev' and guard.get('unchanged')
    assert guard.get('expected_commit') == guard.get('actual_commit') == commit, 'LIVE_DEV_REF_CHANGED'


def safe_file_inventory(root):
    if not root.exists():
        return {}
    result = {}
    for path in sorted(root.rglob('*')):
        if path.is_file() and not path.is_symlink():
            result[str(path.relative_to(root))] = digest(path)
    return result


def run(command, label, *, env=None, cwd=None, timeout=300, log=None):
    if log:
        with log.open('w') as output:
            os.chmod(log, 0o600)
            result = subprocess.run(command, cwd=cwd, env=env, stdout=output,
                                    stderr=subprocess.STDOUT, timeout=timeout)
    else:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True,
                                text=True, timeout=timeout)
    assert result.returncode == 0, label
    return result


def wait(url, token=None, *, namespace=None):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(40):
        headers = {'Authorization': 'Bearer ' + token} if token else {}
        if namespace:
            headers['X-RAG-Namespace'] = namespace
        request = urllib.request.Request(url, headers=headers)
        try:
            with opener.open(request, timeout=4) as response:
                if response.status == 200:
                    if namespace:
                        assert response.headers.get('X-RAG-Namespace') == namespace, 'PERSONAL_RAG_NAMESPACE_MISMATCH'
                        assert response.headers.get('X-RAG-Namespace-Contract') == 'personal-pg-v1', 'PERSONAL_RAG_CONTRACT_MISMATCH'
                    return json.loads(response.read(300000))
        except (OSError, ValueError):
            time.sleep(1)
    raise AssertionError('SERVICE_NOT_READY_' + url.rsplit('/', 1)[-1])


def active(unit):
    result = subprocess.run(['systemctl', 'is-active', unit], capture_output=True,
                            text=True, timeout=15)
    return result.stdout.strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--guard', type=Path, required=True)
    parser.add_argument('--tools', type=Path, required=True)
    parser.add_argument('--embedding-budget', type=int, default=60_000)
    parser.add_argument('--preflight', action='store_true')
    args = parser.parse_args()
    assert os.geteuid() == 0, 'ROOT_REQUIRED'
    assert re.fullmatch('[0-9a-f]{40}', args.commit), 'FULL_COMMIT_REQUIRED'
    assert 0 <= args.embedding_budget <= 1_000_000, 'EMBEDDING_BUDGET_OUT_OF_RANGE'
    os.umask(0o077)
    lock = open('/run/lock/hbcn-develop-release.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    check_guard(args.guard, args.commit)
    release = BASE / 'releases' / args.commit
    current = BASE / 'current'
    old_release = current.resolve(strict=True)
    assert old_release.parent == BASE / 'releases' and old_release != release, 'CURRENT_RELEASE_INVALID'
    stage_path = DATA / 'deploy' / ('stage-' + args.commit + '.json')
    stage = json.loads(stage_path.read_text())
    assert stage.get('phase') == 'stage_ready' and stage.get('commit') == args.commit, 'STAGE_NOT_READY'
    manifest = json.loads((release / 'source-manifest.json').read_text())
    assert manifest.get('commit') == args.commit and manifest.get('source_branch') == 'dev', 'SOURCE_IDENTITY_MISMATCH'
    for name, record in manifest['files'].items():
        assert digest(release / name) == record['sha256'], 'SOURCE_HASH_MISMATCH'
    backend = load_env(CONFIG / 'backend.env')
    rag = load_env(CONFIG / 'rag.env')
    rag_personal = load_env(CONFIG / 'rag-personal.env')
    assert backend.get('BUSINESS_EXECUTION_MODE') == 'postgres'
    assert backend.get('BUSINESS_DATABASE_SCHEMA') == 'hbcn_business_develop'
    assert rag.get('RAG_DATABASE_SCHEMA') == 'hbcn_rag_develop'
    assert rag_personal.get('RAG_ENGINE') == 'postgres'
    assert rag_personal.get('RAG_PERSONAL_NAMESPACES_ENABLED') in ('true', 'True', '1')
    assert rag_personal.get('RAG_DATABASE_SCHEMA') == 'hbcn_rag_personal_develop'
    assert rag_personal.get('RAG_DATA_DIR') == '/var/lib/hbcn/develop/rag-personal'
    personal_port = int(rag_personal['HBCN_RAG_PORT'])
    assert 1 <= personal_port <= 65535
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    business_url, rag_url = make_url(backend['DATABASE_URL']), make_url(rag['RAG_DATABASE_URL'])
    assert (business_url.host, business_url.port, business_url.database) == (
        rag_url.host, rag_url.port, rag_url.database), 'DATABASE_TARGET_MISMATCH'
    assert backend.get('RAG_BASE_URL') == 'http://127.0.0.1:18321', 'CROSS_ENV_RAG'
    assert backend.get('ASSISTANT_RUNTIME_URL') == 'http://127.0.0.1:18311', 'CROSS_ENV_RUNTIME'
    required_active = [unit for unit in UNITS if unit != 'hbcn-worker@develop.service']
    assert all(active(unit) == 'active' for unit in required_active), 'DEVELOP_UNIT_NOT_ACTIVE'
    assert active('hbcn-worker@develop.service') in ('active', 'inactive'), 'DEVELOP_WORKER_STATE_INVALID'

    env = {'PATH': '/opt/hbcn/tooling:/usr/local/bin:/usr/bin:/bin',
           'HOME': str(DATA / 'runtime'), 'LANG': 'C.UTF-8',
           'PYTHONDONTWRITEBYTECODE': '1', 'OMP_NUM_THREADS': '1'}
    probe = r'''
import json
from sqlalchemy import text
from app.database import engine
with engine.connect() as db:
 db.execute(text('SET TRANSACTION READ ONLY'))
 assert db.execute(text('select current_schema()')).scalar_one() == 'hbcn_business_develop'
 busy=db.execute(text("SELECT count(*) FROM procrastinate_jobs WHERE task_name='hbcn.execute' AND status::text IN ('todo','doing','aborting')")).scalar_one()
 runs=db.execute(text("SELECT count(*) FROM assistant_runs WHERE status IN ('running','queued')")).scalar_one()
 counts={}
 for table in ('review_tasks','users','assistant_rag_public_submissions','assistant_skill_publications'):
  present=db.execute(text("SELECT to_regclass(:name)"),{'name':table}).scalar_one()
  counts[table]=None if present is None else db.execute(text('SELECT count(*) FROM "'+table+'"')).scalar_one()
 maker=db.execute(text("SELECT id FROM users WHERE role='OPERATOR' AND is_active IS TRUE ORDER BY id LIMIT 1")).scalar_one_or_none()
 print(json.dumps({'active_jobs':busy,'active_runs':runs,'counts':counts,'maker_user_id':maker}))
'''
    result = run([str(release / '.venvs/backend/bin/python'), '-c', probe], 'QUEUE_PROBE_FAILED',
                 env={**os.environ, **backend, **env}, cwd=release / 'code/backend')
    queue = json.loads(result.stdout)
    assert type(queue.get('maker_user_id')) is int and queue['maker_user_id'] > 0, 'ACTIVE_MAKER_NOT_FOUND'
    assert queue['active_jobs'] == 0 and queue['active_runs'] == 0, 'DEVELOP_QUEUE_BUSY'
    rag_probe = r'''
import json, os
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
engine = create_engine(make_url(os.environ['RAG_DATABASE_URL']))
with engine.connect() as db:
 db.execute(text('SET TRANSACTION READ ONLY'))
 if os.environ['RAG_DATABASE_SCHEMA'] == 'hbcn_rag_develop':
  schemas = ['hbcn_rag_develop']
 else:
  schemas = [row[0] for row in db.execute(text(
   "SELECT schema_name FROM information_schema.schemata WHERE schema_name ~ '^ragp_[a-z0-9_]+$' ORDER BY schema_name"
  ))]
 busy = {}
 for schema in schemas:
  exists = db.execute(text('SELECT to_regclass(:name)'), {'name': schema + '.documents'}).scalar_one()
  if exists is None:
   continue
  busy[schema] = db.execute(text(
   'SELECT count(*) FROM "' + schema + '".documents WHERE state IN (\'queued\',\'processing\')'
  )).scalar_one()
assert not any(busy.values()), 'RAG_INGESTION_BUSY'
print(json.dumps({'schemas_checked': len(schemas), 'busy_by_schema': busy}))
'''
    def check_rag_queues():
        return {
            name: json.loads(run(
                [str(release / '.venvs/rag-service/bin/python'), '-c', rag_probe],
                name.upper() + '_RAG_QUEUE_BUSY_OR_UNAVAILABLE',
                env={**os.environ, **config, **env}, cwd=release / 'code/rag-service',
            ).stdout)
            for name, config in (('shared', rag), ('personal', rag_personal))
        }

    rag_queues = check_rag_queues()
    state = {'environment': 'develop', 'commit': args.commit, 'old_commit': old_release.name,
             'active_jobs_before': queue['active_jobs'], 'active_runs_before': queue['active_runs'],
             'shared_rag_queue_before': rag_queues['shared'],
             'personal_rag_queue_before': rag_queues['personal'],
             'embedding_budget_per_6_seconds': args.embedding_budget,
             'counts_before': queue['counts'], 'preview_changed': False,
             'model_ocr_embedding_calls': 0, 'business_data_reset': False}
    state['units_before'] = {unit: active(unit) for unit in UNITS}
    if args.preflight:
        print(json.dumps({**state, 'phase': 'preflight_ready'}, indent=2))
        return

    stamp = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup = Path('/var/backups/hbcn-develop') / (stamp + '-release-' + args.commit[:7])
    backup.mkdir(parents=True, mode=0o700, exist_ok=False)
    state['backup'] = str(backup)
    for name in ('backend.env', 'runtime.env', 'rag.env', 'rag-personal.env'):
        state.setdefault('config_sha256', {})[name] = digest(CONFIG / name)
    backup_paths = [CONFIG, Path('/etc/nginx/sites-enabled/hbcn-dual-env.conf')]
    backup_paths.extend(SYSTEMD / (unit + '.d') for unit in UNITS)
    backup_paths.extend([SYSTEMD / 'hbcn@develop.target.d', SYSTEMD / 'hbcn-worker@.service'])
    with tarfile.open(backup / 'configuration.tar.gz', 'w:gz', dereference=False) as archive:
        for path in backup_paths:
            if path.exists() or path.is_symlink():
                archive.add(path, arcname=path.as_posix().lstrip('/'), recursive=True)
    os.chmod(backup / 'configuration.tar.gz', 0o600)
    state['persistent_sha256_before'] = {
        name: {root: hashlib.sha256(json.dumps(safe_file_inventory(DATA / root), sort_keys=True).encode()).hexdigest()
               for root in paths}
        for name, paths in {'business': ['uploads', 'cache'], 'rag': ['rag/originals'],
                            'rag_personal': ['rag-personal']}.items()}
    def dump_schemas(suffix):
        pgdump = {}
        for label, url_value, schema in (
                ('business', backend['DATABASE_URL'], 'hbcn_business_develop'),
                ('rag', rag['RAG_DATABASE_URL'], 'hbcn_rag_develop'),
                ('rag_personal', rag_personal['RAG_DATABASE_URL'], None)):
            url = make_url(url_value)
            pgdump_env = {**os.environ, 'PGHOST': url.host, 'PGPORT': str(url.port or 5432),
                          'PGUSER': url.username or '', 'PGPASSWORD': url.password or '',
                          'PGDATABASE': url.database or ''}
            target = backup / (label + suffix + '.dump')
            if schema:
                schemas = [schema]
            else:
                personal_engine = create_engine(make_url(url_value))
                with personal_engine.connect() as connection:
                    schemas = [row[0] for row in connection.execute(text(
                        "SELECT schema_name FROM information_schema.schemata "
                        "WHERE schema_name LIKE 'ragp_%' ORDER BY schema_name"))]
                personal_engine.dispose()
            assert schemas, 'PERSONAL_RAG_SCHEMA_INVENTORY_EMPTY'
            command = ['/usr/bin/pg_dump', '--format=custom', '--no-owner', '--no-acl']
            command.extend('--schema=' + name for name in schemas)
            command.extend(['--file=' + str(target)])
            run(command, 'PG_BACKUP_FAILED_' + label,
                env=pgdump_env, timeout=900)
            os.chmod(target, 0o600)
            pgdump[label] = digest(target)
        return pgdump
    pgdump = dump_schemas('')
    state['pg_dump_sha256'] = pgdump
    state['old_current'] = str(old_release)
    state['phase'] = 'backups_ready'
    (backup / 'activation.json').write_text(json.dumps(state, indent=2) + '\n')
    os.chmod(backup / 'activation.json', 0o600)

    switched = False
    old_conf = {}
    for unit in UNITS:
        dropin = SYSTEMD / (unit + '.d') / 'release.conf'
        old_conf[str(dropin)] = dropin.read_text() if dropin.exists() else None
    def restore_release_conf():
        for path, content in old_conf.items():
            target = Path(path)
            if content is None:
                target.unlink(missing_ok=True)
            else:
                target.parent.mkdir(mode=0o755, exist_ok=True)
                target.write_text(content)
        subprocess.run(['systemctl', 'daemon-reload'], check=False, timeout=30)
    try:
        for unit in UNITS:
            run(['systemctl', 'stop', unit], 'STOP_FAILED_' + unit, timeout=240)
        # The queue must still be empty after writers have stopped.
        result = run([str(release / '.venvs/backend/bin/python'), '-c', probe], 'QUEUE_RECHECK_FAILED',
                     env={**os.environ, **backend, **env}, cwd=release / 'code/backend')
        queue = json.loads(result.stdout)
        assert queue['active_jobs'] == 0 and queue['active_runs'] == 0, 'DEVELOP_QUEUE_CHANGED'
        rag_queues = check_rag_queues()
        state['shared_rag_queue_quiesced'] = rag_queues['shared']
        state['personal_rag_queue_quiesced'] = rag_queues['personal']
        pgdump = dump_schemas('-quiesced')
        state['pg_dump_sha256_quiesced'] = pgdump
        (backup / 'activation.json').write_text(json.dumps(state, indent=2) + '\n')
        os.chmod(backup / 'activation.json', 0o600)
        run([str(release / '.venvs/backend/bin/python'), '-m', 'app.execution.migrate'],
            'ADDITIVE_BUSINESS_MIGRATION_FAILED', env={**os.environ, **backend, **env},
            cwd=release / 'code/backend', timeout=300,
            log=backup / 'business-migration.log')
        for name, target in (('uploads', DATA / 'uploads'), ('parser_data', DATA / 'cache/parser-data')):
            link = release / 'code/backend' / name
            assert target.is_dir(), 'PERSISTENT_TARGET_MISSING_' + name
            if link.is_symlink():
                assert link.resolve() == target.resolve(), 'PERSISTENT_LINK_MISMATCH_' + name
            else:
                assert not link.exists(), 'PERSISTENT_LINK_COLLISION_' + name
                link.symlink_to(target, target_is_directory=True)
        commands = {
            'hbcn-api@develop.service': (release / '.venvs/backend/bin/python')
                .as_posix() + ' -m uvicorn app.main:app --host 127.0.0.1 --port 18301 --workers 1 --no-access-log',
            'hbcn-worker@develop.service': (release / '.venvs/backend/bin/python')
                .as_posix() + ' -m app.execution.worker',
            'hbcn-runtime@develop.service': '/opt/hbcn/tooling/bun run dist/index.js',
            'hbcn-rag@develop.service': (release / '.venvs/rag-service/bin/python')
                .as_posix() + ' -m uvicorn app.main:app --host 127.0.0.1 --port 18321 --workers 1 --no-access-log',
            'hbcn-rag-personal@develop.service': (release / '.venvs/rag-service/bin/python')
                .as_posix() + ' -m uvicorn app.main:app --host 127.0.0.1 --port ' + str(personal_port) + ' --workers 1 --no-access-log',
        }
        components = {'api': 'backend', 'worker': 'backend', 'runtime': 'assistant-runtime',
                      'rag': 'rag-service', 'rag-personal': 'rag-service'}
        for unit, command in commands.items():
            kind = unit.split('@', 1)[0].removeprefix('hbcn-')
            if kind in ('rag', 'rag-personal'):
                command = (
                    f'EMBEDDING_RATE_LIMIT_TOKENS={args.embedding_budget} '
                    'EMBEDDING_RATE_LIMIT_WINDOW_SECONDS=6 '
                    f'EMBEDDING_RATE_LIMIT_STATE_FILE={DATA / "embedding-pacing.state"} ' + command
                )
            dropin = SYSTEMD / (unit + '.d') / 'release.conf'
            dropin.parent.mkdir(mode=0o755, exist_ok=True)
            content = ('[Service]\nWorkingDirectory=' + str(release / 'code' / components[kind]) +
                       '\nExecStart=\nExecStart=/usr/bin/env ' + command + '\n')
            dropin.write_text(content)
            os.chmod(dropin, 0o644)
        run(['systemd-analyze', 'verify', *UNITS], 'SYSTEMD_VERIFY_FAILED')
        run(['systemctl', 'daemon-reload'], 'DAEMON_RELOAD_FAILED')
        ready = {'environment': 'develop', 'source_branch': 'dev', 'commit': args.commit,
                 'deployed_at_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
                 'components': {name: args.commit for name in ['frontend', 'backend', 'worker', 'runtime', 'rag', 'rag_personal']},
                 'full_business_acceptance': False}
        frontend_release = release / 'code/frontend/dist/release.json'
        frontend_release.write_text(json.dumps(ready, indent=2) + '\n')
        os.chmod(frontend_release, 0o644)
        (release / '.hbcn-release-ready').write_text(args.commit + '\n')
        os.chmod(release / '.hbcn-release-ready', 0o644)
        check_guard(args.guard, args.commit)
        temporary = BASE / ('current-next-' + args.commit)
        assert not temporary.exists() and not temporary.is_symlink(), 'CURRENT_TEMP_EXISTS'
        temporary.symlink_to(release, target_is_directory=True)
        os.replace(temporary, current)
        switched = True
        for unit in ('hbcn-runtime@develop.service', 'hbcn-rag@develop.service',
                     'hbcn-rag-personal@develop.service'):
            run(['systemctl', 'start', unit], 'START_FAILED_' + unit, timeout=240)
        wait('http://127.0.0.1:18311/readyz', load_env(CONFIG / 'runtime.env')['ASSISTANT_RUNTIME_TOKEN'])
        wait('http://127.0.0.1:18321/api/v1/ready', load_env(CONFIG / 'rag.env')['SERVICE_TOKEN'])
        maker_id = queue['maker_user_id']
        namespace = 'u_' + hmac.new(
            backend['JWT_SECRET'].encode(), f'assistant-personal-rag:{maker_id}'.encode(),
            hashlib.sha256).hexdigest()[:32]
        wait('http://127.0.0.1:' + str(personal_port) + '/api/v1/ready',
             rag_personal['SERVICE_TOKEN'], namespace=namespace)
        run(['systemctl', 'start', 'hbcn-api@develop.service'], 'START_API_FAILED', timeout=240)
        wait('http://127.0.0.1:18301/api/health')
        run(['systemctl', 'start', 'hbcn-worker@develop.service'], 'START_WORKER_FAILED', timeout=240)
        assert all(active(unit) == 'active' for unit in UNITS), 'NEW_RELEASE_UNITS_NOT_ACTIVE'
        state.update(phase='services_ready', new_current=str(release), migration='additive',
                     pg_dump_sha256=pgdump)
        (backup / 'activation.json').write_text(json.dumps(state, indent=2) + '\n')
        os.chmod(backup / 'activation.json', 0o600)
        print(json.dumps(state, indent=2))
    except Exception:
        if switched:
            for unit in UNITS:
                subprocess.run(['systemctl', 'stop', unit], capture_output=True, timeout=240)
            restore = BASE / ('current-restore-' + args.commit)
            if not restore.exists():
                restore.symlink_to(old_release, target_is_directory=True)
                os.replace(restore, current)
            restore_release_conf()
            for unit in UNITS:
                subprocess.run(['systemctl', 'start', unit], capture_output=True, timeout=240)
        else:
            restore_release_conf()
            # Preflight requires every develop unit to be active. Restore all of
            # them even when a stop command failed after stopping its unit.
            for unit in UNITS:
                subprocess.run(['systemctl', 'start', unit], capture_output=True, timeout=240)
        raise


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error_type': type(error).__name__,
                          'reason': str(error) if isinstance(error, AssertionError) else 'private activation backup/log retained'}))
        raise SystemExit(1)
