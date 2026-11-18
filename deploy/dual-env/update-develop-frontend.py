#!/usr/bin/env python3
"""Build and switch an approved frontend-only develop repair without restarting services.

Requires an immutable package and a fresh live-dev receipt. Existing develop
backend/runtime dependencies remain owned by their original release; component
versions explicitly retain those SHAs. No database migration or business calls.
"""
import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import subprocess
import tarfile
import urllib.parse
import urllib.request

BASE = Path('/opt/hbcn/develop')
DATA = Path('/var/lib/hbcn/develop')
ALLOWED_CHANGES = {
    'upload-http': {'code/frontend/src/views/CreateTaskView.tsx', 'code/frontend/src/parsing/uploadId.ts'},
    'public-trial-login': {'code/frontend/src/views/LoginView.tsx', 'code/frontend/src/assistant/KnowledgeLibrary.tsx'},
}
UNITS = ['hbcn-' + kind + '@' + env + '.service'
         for env in ['develop', 'preview'] for kind in ['api', 'worker', 'runtime', 'rag']]
UNITS += ['hbcn-execution-acceptance-' + kind + '.service' for kind in ['api', 'worker', 'runtime', 'web']]
UNITS += ['hbcn-rag-personal@' + env + '.service' for env in ['develop', 'preview']]
UNITS += ['nginx.service']


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def service_states():
    result = {}
    for unit in UNITS:
        p = subprocess.run(['systemctl', 'show', unit, '--property=ActiveState,MainPID,NRestarts,WorkingDirectory'],
                           capture_output=True, text=True, timeout=10)
        result[unit] = dict(s.split('=', 1) for s in p.stdout.splitlines() if '=' in s)
    return result


def configuration_hashes():
    paths = [Path('/etc/hbcn/develop'), Path('/etc/hbcn/preview'),
             Path('/etc/nginx/sites-enabled/hbcn-dual-env.conf')]
    for env in ['develop', 'preview']:
        for kind in ['api', 'worker', 'runtime', 'rag', 'rag-personal']:
            paths.append(Path('/etc/systemd/system/hbcn-' + kind + '@' + env + '.service.d'))
        paths.append(Path('/etc/systemd/system/hbcn@' + env + '.target.d'))
    result = {}
    for path in paths:
        for item in path.rglob('*') if path.is_dir() else [path]:
            if item.is_file():
                result[str(item)] = sha(item)
    return result


def check_guard(path, commit):
    receipt = json.loads(path.read_text())
    age = (datetime.datetime.now(datetime.timezone.utc) -
           datetime.datetime.fromisoformat(receipt['checked_at_utc'].replace('Z', '+00:00'))).total_seconds()
    assert 0 <= age <= 90, 'LIVE_DEV_RECEIPT_TOO_OLD'
    assert receipt['ref'] == 'refs/heads/dev', 'WRONG_BRANCH'
    assert receipt['unchanged'] and receipt['expected_commit'] == receipt['actual_commit'] == commit, 'LIVE_DEV_CHANGED'


def write_json(path, value, mode=0o600):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    os.chmod(path, mode)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=['stage', 'switch'], required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--expected-current', required=True)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--guard', type=Path, required=True)
    parser.add_argument('--repair-kind', choices=sorted(ALLOWED_CHANGES), default='upload-http')
    args = parser.parse_args()
    assert os.geteuid() == 0, 'ROOT_REQUIRED'
    assert all(re.fullmatch('[a-f0-9]{40}', x) for x in [args.commit, args.expected_current]), 'FULL_SHA_REQUIRED'
    assert args.commit != args.expected_current, 'NEW_COMMIT_REQUIRED'
    os.umask(0o022)
    lock = open('/run/lock/hbcn-develop-release.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    check_guard(args.guard, args.commit)
    old = BASE / 'releases' / args.expected_current
    release = BASE / 'releases' / args.commit
    assert (BASE / 'current').resolve() == old, 'CURRENT_CHANGED_STOP'
    assert sha(args.package) == args.sha256, 'PACKAGE_CHANGED'
    with tarfile.open(args.package) as archive:
        members = archive.getmembers()
        manifest = json.loads(archive.extractfile('source-manifest.json').read())
        names = [x.name for x in members]
        assert len(set(names)) == len(names), 'DUPLICATE_ARCHIVE_ENTRY'
        assert set(names) == set(manifest['files']) | {'source-manifest.json'}, 'MANIFEST_MISMATCH'
        assert manifest['commit'] == args.commit and manifest['environment'] == 'develop', 'RELEASE_IDENTITY_MISMATCH'
        assert manifest['source_branch'] == 'dev', 'WRONG_SOURCE_BRANCH'
        for item in members:
            path = PurePosixPath(item.name)
            assert item.isfile() and not path.is_absolute() and '..' not in path.parts, 'UNSAFE_ARCHIVE'
            assert path.name != '.env' and not (path.name.startswith('.env.') and path.name != '.env.example'), 'PRIVATE_CONFIG_IN_PACKAGE'
            if item.name != 'source-manifest.json':
                assert hashlib.sha256(archive.extractfile(item).read()).hexdigest() == manifest['files'][item.name]['sha256'], 'SOURCE_HASH_MISMATCH'
        previous_manifest = json.loads((old / 'source-manifest.json').read_text())
        changed = sorted(name for name in set(manifest['files']) | set(previous_manifest['files'])
                         if manifest['files'].get(name) != previous_manifest['files'].get(name))
        assert changed and set(changed) <= ALLOWED_CHANGES[args.repair_kind], 'NOT_THE_APPROVED_FRONTEND_ONLY_REPAIR'
        for name, record in previous_manifest['files'].items():
            assert sha(old / name) == record['sha256'], 'RUNNING_RELEASE_SOURCE_CHANGED'
        state_path = DATA / 'deploy' / ('frontend-update-' + args.commit + '.json')
        if args.phase == 'stage':
            assert not release.exists() and not state_path.exists(), 'RELEASE_ALREADY_STAGED_REVIEW_REQUIRED'
            old_public = json.loads((old / 'code/frontend/dist/release.json').read_text())
            timestamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            backup = Path('/var/backups/hbcn-develop') / (timestamp + '-frontend-' + args.commit)
            backup.mkdir(mode=0o700)
            state = {'phase': 'staging', 'environment': 'develop', 'commit': args.commit,
                     'old_release': str(old), 'release': str(release), 'package_sha256': args.sha256,
                     'source_changes': changed, 'repair_kind': args.repair_kind, 'backup': str(backup), 'database_changed': False,
                     'model_or_ocr_calls': 0, 'business_uploads': 0, 'backend_restarted': False,
                     'services_before': service_states(), 'configuration_before': configuration_hashes(),
                     'previous_public_release': old_public,
                     'previous_infrastructure_sha256': sha(Path('/etc/hbcn/infrastructure.json'))}
            write_json(backup / 'recovery.json', state)
            write_json(state_path, state)
            release.mkdir(mode=0o755)
            archive.extractall(release, filter='data')
    if args.phase == 'stage':
        account = pwd.getpwnam('hbcn-develop')
        for directory, directories, files in os.walk(release):
            os.chown(directory, account.pw_uid, account.pw_gid)
            for name in files:
                os.chown(Path(directory) / name, account.pw_uid, account.pw_gid)
        # Reuse dependencies only within develop; running processes keep their
        # pinned directories. Retain the old release as a declared dependency.
        (release / '.venvs').symlink_to(old / '.venvs', target_is_directory=True)
        for name in ['dist', 'node_modules']:
            (release / 'code/assistant-runtime' / name).symlink_to(old / 'code/assistant-runtime' / name, target_is_directory=True)
        for name, target in [('uploads', DATA / 'uploads'), ('parser_data', DATA / 'cache/parser-data')]:
            (release / 'code/backend' / name).symlink_to(target, target_is_directory=True)
        # A private copy avoids modifying the running release's writable npm
        # cache or dependency directory. No pip/npm dependency reinstall.
        subprocess.run(['/usr/bin/cp', '-a', '--reflink=auto', str(old / 'code/frontend/node_modules'),
                        str(release / 'code/frontend/node_modules')], check=True, timeout=120)
        work = DATA / 'build' / args.commit
        work.mkdir(mode=0o700)
        os.chown(work, account.pw_uid, account.pw_gid)
        env = {'PATH': '/opt/hbcn/tooling:/usr/local/bin:/usr/bin:/bin', 'HOME': str(work), 'LANG': 'C.UTF-8'}
        if args.repair_kind == 'public-trial-login':
            env['VITE_PUBLIC_TRIAL_LOGIN'] = 'true'
        log = DATA / 'deploy' / ('frontend-build-' + args.commit + '.log')
        with log.open('w') as output:
            os.chmod(log, 0o600)
            p = subprocess.run(['/usr/sbin/runuser', '-u', 'hbcn-develop', '--', '/usr/bin/npm', 'run', 'build'],
                               cwd=release / 'code/frontend', env=env, stdout=output, stderr=subprocess.STDOUT, timeout=300)
        assert p.returncode == 0, 'FRONTEND_BUILD_FAILED_PRIVATE_LOG_RETAINED'
        dist = release / 'code/frontend/dist'
        assert (dist / 'index.html').is_file(), 'NO_FRONTEND_INDEX'
        if args.repair_kind == 'public-trial-login':
            # The user explicitly chose publicly shared trial credentials.
            # Read only the dedicated two-role account file; never serialize
            # environment files, service tokens or arbitrary user accounts.
            accounts = json.loads(Path('/etc/hbcn/develop/accounts.json').read_text())
            assert set(accounts) == {'operator', 'reviewer'}, 'TRIAL_ACCOUNT_CONTRACT_CHANGED'
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            presets = []
            login_checks = []
            for role, label in [('operator', '业务经办人'), ('reviewer', '审核人员')]:
                configured = accounts[role]
                assert {'username', 'password'} <= set(configured) <= {'username', 'password', 'label'}, 'NON_TRIAL_ACCOUNT_FIELDS'
                account = {key: configured[key] for key in ['username', 'password']}
                names = {'operator': {'trial_operator', 'maker'}, 'reviewer': {'trial_reviewer', 'checker'}}
                assert account['username'] in names[role] and account['password'], 'DEDICATED_TRIAL_ACCOUNT_REQUIRED'
                body = urllib.parse.urlencode(account).encode()
                request = urllib.request.Request('http://127.0.0.1:18301/api/auth/login', data=body,
                                                 headers={'Content-Type': 'application/x-www-form-urlencoded'})
                with opener.open(request, timeout=15) as response:
                    result = json.loads(response.read())
                    assert response.status == 200 and result['role'] == role and result.get('access_token'), 'REAL_TRIAL_LOGIN_FAILED'
                request = urllib.request.Request('http://127.0.0.1:18301/api/auth/me',
                                                 headers={'Authorization': 'Bearer ' + result['access_token']})
                with opener.open(request, timeout=15) as response:
                    me = json.loads(response.read())
                    assert response.status == 200 and me['role'] == role and me['username'] == account['username'], 'REAL_ROLE_MISMATCH'
                presets.append({'label': label, **account})
                login_checks.append({'role': role, 'login_status': 200, 'identity_status': 200})
            write_json(dist / 'login-prefill.json', {'accounts': presets}, 0o644)
            state.update(public_trial_login_enabled=True, public_account_count=2,
                         real_trial_account_checks=login_checks)
        state['built_asset_sha256'] = {str(p.relative_to(dist)): sha(p) for p in dist.rglob('*') if p.is_file()}
        # Preserve content-addressed old assets for tabs opened before cutover.
        retained = []
        for source in (old / 'code/frontend/dist/assets').rglob('*'):
            if source.is_file():
                target = dist / 'assets' / source.relative_to(old / 'code/frontend/dist/assets')
                if target.exists():
                    assert sha(target) == sha(source), 'ASSET_NAME_HASH_COLLISION'
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(source.read_bytes())
                    retained.append(str(target.relative_to(dist)))
        for directory, directories, files in os.walk(dist):
            os.chmod(directory, 0o755)
            for name in files:
                path = Path(directory) / name
                assert not path.is_symlink(), 'STATIC_ASSET_SYMLINK'
                os.chmod(path, 0o644)
        for name, record in manifest['files'].items():
            assert sha(release / name) == record['sha256'], 'BUILD_CHANGED_INPUT_SOURCE'
        assert service_states() == state['services_before'], 'SERVICE_CHANGED_DURING_STAGE'
        assert configuration_hashes() == state['configuration_before'], 'CONFIGURATION_CHANGED_DURING_STAGE'
        state.update(phase='frontend_stage_ready', at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                     source_files_verified=len(manifest['files']), retained_previous_assets=retained,
                     dependency_release=str(old), dependency_install_calls=0)
        write_json(state_path, state)
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return
    state = json.loads(state_path.read_text())
    assert state['phase'] == 'frontend_stage_ready', 'STAGE_NOT_READY'
    assert state['package_sha256'] == args.sha256 and state['commit'] == args.commit, 'STAGED_IDENTITY_CHANGED'
    assert state['repair_kind'] == args.repair_kind, 'REPAIR_KIND_CHANGED'
    assert configuration_hashes() == state['configuration_before'], 'CONFIGURATION_CHANGED_STOP'
    assert service_states() == state['services_before'], 'SERVICES_CHANGED_STOP'
    for name, record in manifest['files'].items():
        assert sha(release / name) == record['sha256'], 'STAGED_SOURCE_CHANGED'
    for name, digest in state['built_asset_sha256'].items():
        assert sha(release / 'code/frontend/dist' / name) == digest, 'BUILD_ARTIFACT_CHANGED'
    public = dict(state['previous_public_release'])
    public.update(commit=args.commit, deployed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                  deployment_scope='frontend_only', full_business_acceptance=False,
                  previous_application_commit=args.expected_current)
    public['components'] = {**public['components'], 'frontend': args.commit}
    public['dependency_release'] = str(old)
    if args.repair_kind == 'public-trial-login':
        public['public_trial_login'] = {'enabled': True, 'roles': ['operator', 'reviewer'], 'configuration': '/login-prefill.json'}
    write_json(release / 'code/frontend/dist/release.json', public, 0o644)
    (release / '.hbcn-release-ready').write_text(args.commit + '\n')
    infrastructure = Path('/etc/hbcn/infrastructure.json')
    assert sha(infrastructure) == state['previous_infrastructure_sha256'], 'INFRASTRUCTURE_RECORD_CHANGED_STOP'
    infra = json.loads(infrastructure.read_text())
    other_entries = {k: v for k, v in infra.get('published_environments', {}).items() if k != 'develop'}
    check_guard(args.guard, args.commit)
    temp = BASE / ('current-next-' + args.commit)
    assert not temp.exists() and not temp.is_symlink(), 'CURRENT_TEMP_COLLISION'
    temp.symlink_to(release, target_is_directory=True)
    os.replace(temp, BASE / 'current')
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        for path in ['/', '/api/health', '/release.json']:
            request = urllib.request.Request('http://127.0.0.1' + path, headers={'Host': 'develop.101.201.232.81.sslip.io'})
            with opener.open(request, timeout=10) as response:
                assert response.status == 200, 'POST_SWITCH_HTTP_FAILED'
                if path == '/release.json':
                    assert json.loads(response.read())['commit'] == args.commit, 'PUBLIC_RELEASE_STALE'
        assert configuration_hashes() == state['configuration_before'], 'CONFIGURATION_CHANGED_AFTER_SWITCH'
        assert service_states() == state['services_before'], 'SERVICE_CHANGED_AFTER_SWITCH'
    except Exception:
        restore = BASE / ('current-restore-' + args.commit)
        restore.symlink_to(old, target_is_directory=True)
        os.replace(restore, BASE / 'current')
        state.update(phase='static_switch_failed_previous_pointer_restored', at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
        write_json(state_path, state)
        raise
    infra.setdefault('published_environments', {})['develop'] = public
    assert {k: v for k, v in infra['published_environments'].items() if k != 'develop'} == other_entries
    temp_record = infrastructure.with_suffix('.frontend-update.tmp')
    write_json(temp_record, infra)
    os.replace(temp_record, infrastructure)
    state.update(phase='frontend_switched_basic_health_passed', at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                 public_release=public, services_after=service_states(), configuration_after=configuration_hashes(),
                 nginx_reloaded=False, preview_changed=False, acceptance_changed=False)
    write_json(state_path, state)
    print(json.dumps(state, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error_type': type(error).__name__, 'reason': str(error) if isinstance(error, AssertionError) else 'private log retained; no database migration performed'}))
        raise SystemExit(1)
