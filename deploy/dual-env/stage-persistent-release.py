#!/usr/bin/env python3
"""Build a fixed Git release without changing current, configuration or data.

Run as root on ECS. Unlike first-release tooling, this stages all develop
components and builds the develop RAG runtime without touching its data schema.
The package must come from package-release.py and an explicitly approved SHA.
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
from release_contract import finalize_stage


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_archive(archive, environment, commit):
    members = archive.getmembers()
    names = [member.name for member in members]
    assert len(names) == len(set(names)), 'DUPLICATE_ARCHIVE_ENTRY'
    manifest = json.loads(archive.extractfile('source-manifest.json').read())
    assert manifest['commit'] == commit, 'COMMIT_MISMATCH'
    assert manifest['environment'] == environment, 'ENVIRONMENT_MISMATCH'
    assert manifest['source_branch'] == {'develop': 'dev', 'preview': 'main'}[environment], 'BRANCH_MISMATCH'
    assert set(names) == set(manifest['files']) | {'source-manifest.json'}, 'ARCHIVE_MANIFEST_MISMATCH'
    for member in members:
        path = PurePosixPath(member.name)
        assert member.isfile() and not path.is_absolute() and '..' not in path.parts, 'UNSAFE_ARCHIVE_ENTRY'
        if member.name == 'source-manifest.json':
            continue
        assert path.name != '.env' and not (path.name.startswith('.env.') and path.name != '.env.example'), 'SECRET_CONFIG_IN_PACKAGE'
        assert hashlib.sha256(archive.extractfile(member).read()).hexdigest() == manifest['files'][member.name]['sha256'], 'SOURCE_DIGEST_MISMATCH'
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--environment', choices=['develop', 'preview'], required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--public-trial-login', action='store_true', help='Build the explicitly authorized public trial-role login')
    args = parser.parse_args()
    assert os.geteuid() == 0, 'ROOT_REQUIRED'
    assert re.fullmatch('[0-9a-f]{40}', args.commit), 'FULL_GIT_COMMIT_REQUIRED'
    os.umask(0o077)
    lock = open('/run/lock/hbcn-' + args.environment + '-release.lock', 'a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert digest(args.package) == args.sha256, 'PACKAGE_DIGEST_MISMATCH'
    base = Path('/opt/hbcn') / args.environment
    release = base / 'releases' / args.commit
    with tarfile.open(args.package) as archive:
        manifest = verify_archive(archive, args.environment, args.commit)
        if args.resume:
            assert release.is_dir(), 'RESUME_RELEASE_MISSING'
        else:
            assert not release.exists(), 'RELEASE_ALREADY_EXISTS'
            release.mkdir(mode=0o755)
            archive.extractall(release, filter='data')
    account = pwd.getpwnam('hbcn-' + args.environment)
    data = Path('/var/lib/hbcn') / args.environment
    work = data / 'build' / args.commit
    work.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chown(work, account.pw_uid, account.pw_gid)
    deploy = data / 'deploy'
    state_path = deploy / ('stage-' + args.commit + '.json')
    state = {'environment': args.environment, 'commit': args.commit, 'release': str(release),
             'package_sha256': args.sha256, 'completed': [], 'current_changed': False,
             'database_changed': False, 'model_or_ocr_calls': 0,
             'rag_republished': args.environment == 'preview'}
    state['public_trial_login_enabled'] = args.public_trial_login
    if args.resume:
        previous = json.loads(state_path.read_text())
        assert previous['commit'] == args.commit and previous['package_sha256'] == args.sha256, 'RESUME_IDENTITY_CHANGED'
        assert previous.get('public_trial_login_enabled', False) == args.public_trial_login, 'RESUME_PUBLIC_LOGIN_BUILD_FLAG_CHANGED'
        assert previous['phase'] == 'failed', 'RESUME_REQUIRES_REVIEWED_FAILED_BUILD'
        state['completed'] = previous['completed']
    for name, record in manifest['files'].items():
        assert digest(release / name) == record['sha256'], 'STAGED_SOURCE_CHANGED'
    for directory, directories, names in os.walk(release, followlinks=False):
        if args.resume and ('node_modules' in Path(directory).parts or '.venvs' in Path(directory).parts):
            directories[:] = []
            continue
        os.chown(directory, account.pw_uid, account.pw_gid)
        os.chmod(directory, 0o755)
        for name in names:
            path = Path(directory) / name
            if not path.is_symlink():
                os.chown(path, account.pw_uid, account.pw_gid)
    def save(phase):
        state.update(phase=phase, at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
        state_path.write_text(json.dumps(state, indent=2) + '\n')
        os.chmod(state_path, 0o600)
    environment = {'PATH': '/opt/hbcn/tooling:/usr/local/bin:/usr/bin:/bin', 'HOME': str(work),
                   'LANG': 'C.UTF-8', 'PYTHONDONTWRITEBYTECODE': '1', 'OMP_NUM_THREADS': '1',
                   'PIP_INDEX_URL': 'https://mirrors.aliyun.com/pypi/simple',
                   'PIP_CACHE_DIR': str(work / 'pip-cache'), 'BUN_INSTALL_CACHE_DIR': str(work / 'bun-cache')}
    if args.public_trial_login:
        environment['VITE_PUBLIC_TRIAL_LOGIN'] = 'true'
    python = str(release / '.venvs/backend/bin/python')
    # Read only the previously accepted dependency inventory, never its venv or
    # writable node_modules. Pin transitive packages into this release's venv.
    accepted = Path('/var/lib/hbcn/execution-acceptance/deploy/dependencies-42f0d48b818d642d-pip-freeze.txt')
    assert digest(accepted) == 'cc82c688f19644c6d0c029b7e1a651f2fc01cb68e04cba57ddbbc939e2812cca', 'ACCEPTED_INVENTORY_CHANGED'
    constraints = work / 'accepted-python-constraints.txt'
    lines = [line for line in accepted.read_text().splitlines()
             if re.fullmatch(r'[A-Za-z0-9_.-]+==[^\s]+', line) and not line.lower().startswith('hbcn-assistant==')]
    assert len(lines) > 35, 'ACCEPTED_INVENTORY_INCOMPLETE'
    constraints.write_text('\n'.join(lines) + '\n')
    os.chmod(constraints, 0o644)
    state['python_constraints_sha256'] = digest(constraints)
    steps = [
        ('backend_venv', ['/usr/bin/python3.12', '-m', 'venv', str(release / '.venvs/backend')], release),
        ('backend_dependencies', [python, '-m', 'pip', 'install', '--disable-pip-version-check', '-c', str(constraints), '-r', 'requirements-assistant.txt'], release / 'code/backend'),
        ('backend_pip_check', [python, '-m', 'pip', 'check'], release),
        ('backend_imports', [python, '-c', 'import fastapi,sqlalchemy,psycopg2,psycopg,psycopg_pool,procrastinate,alembic,pdfplumber,pypdfium2,xparse_client,hbcn_assistant; print("dependency imports OK; application not started")'], release),
        ('frontend_dependencies', ['/usr/bin/npm', 'ci', '--ignore-scripts', '--no-audit', '--no-fund'], release / 'code/frontend'),
        ('frontend_build', ['/usr/bin/npm', 'run', 'build'], release / 'code/frontend'),
        ('runtime_dependencies', ['/opt/hbcn/tooling/bun', 'install', '--frozen-lockfile', '--ignore-scripts'], release / 'code/assistant-runtime'),
        ('runtime_build', ['/opt/hbcn/tooling/bun', 'run', 'build'], release / 'code/assistant-runtime'),
        ('runtime_sdk_versions', ['/opt/hbcn/tooling/bun', '-e', 'console.log(JSON.stringify({sdk:require("@opencode/sdk/package.json").version,plugin:require("@opencode/plugin/package.json").version}))'], release / 'code/assistant-runtime'),
    ]
    if args.environment in {'develop', 'preview'}:
        rag_python = str(release / '.venvs/rag-service/bin/python')
        steps += [
            ('rag_venv', ['/usr/bin/python3.12', '-m', 'venv', str(release / '.venvs/rag-service')], release),
            ('rag_dependencies', [rag_python, '-m', 'pip', 'install', '--disable-pip-version-check', '-r', 'requirements.txt'], release / 'code/rag-service'),
            ('rag_pip_check', [rag_python, '-m', 'pip', 'check'], release),
        ]
    try:
        for label, command, cwd in steps:
            if label in state['completed']:
                continue
            save(label)
            log = deploy / ('stage-' + args.commit + '-' + label + '.log')
            with log.open('w') as output:
                os.chmod(log, 0o600)
                process = subprocess.run(['/usr/sbin/runuser', '-u', account.pw_name, '--', *command],
                                         cwd=cwd, env=environment, stdout=output, stderr=subprocess.STDOUT, timeout=1500)
            assert process.returncode == 0, 'BUILD_STEP_FAILED_' + label
            state['completed'].append(label)
        for name, record in manifest['files'].items():
            assert digest(release / name) == record['sha256'], 'BUILD_CHANGED_INPUT_SOURCE'
        assert (release / 'code/frontend/dist/index.html').is_file(), 'FRONTEND_ARTIFACT_MISSING'
        assert (release / 'code/assistant-runtime/dist/index.js').is_file(), 'RUNTIME_ARTIFACT_MISSING'
        # Private build umask must not make public Vite assets unreadable to
        # nginx's separate www-data user. Scope this solely to generated dist.
        for directory, directories, names in os.walk(release / 'code/frontend/dist', followlinks=False):
            os.chmod(directory, 0o755)
            for name in names:
                path = Path(directory) / name
                assert not path.is_symlink(), 'UNEXPECTED_PUBLIC_ASSET_SYMLINK'
                os.chmod(path, 0o644)
        process = subprocess.run([python, '-m', 'pip', 'freeze'], capture_output=True, timeout=30)
        assert process.returncode == 0, 'DEPENDENCY_INVENTORY_FAILED'
        inventory = deploy / ('stage-' + args.commit + '-pip-freeze.txt')
        inventory.write_bytes(process.stdout)
        os.chmod(inventory, 0o600)
        state['resolved_python_sha256'] = digest(inventory)
        state['frontend_index_sha256'] = digest(release / 'code/frontend/dist/index.html')
        state['runtime_bundle_sha256'] = digest(release / 'code/assistant-runtime/dist/index.js')
        state['release_contract'] = finalize_stage(release, data, args.commit, args.environment)
        save('stage_ready')
    except Exception as error:
        state['failed_step'] = state.get('phase')
        state['error_type'] = type(error).__name__
        save('failed')
        raise
    print(json.dumps(state, indent=2))


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'error_type': type(error).__name__, 'reason': str(error) if isinstance(error, AssertionError) else 'private stage log retained'}))
        raise SystemExit(1)
