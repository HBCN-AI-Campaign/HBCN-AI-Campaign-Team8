"""Small filesystem contract shared by stage and activation; no services or DB writes."""
import datetime
import json
import os
from pathlib import Path
import re
import tempfile


def atomic_write(path, body, mode=0o644):
    path = Path(path)
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def inspect_release(release, data, commit, environment, require_marker=True):
    release, data = Path(release), Path(data)
    assert re.fullmatch('[0-9a-f]{40}', commit), 'FULL_COMMIT_REQUIRED'
    assert environment in {'preview', 'develop'}, 'ENVIRONMENT_INVALID'
    assert release.is_dir() and release.name == commit, 'RELEASE_IDENTITY_MISMATCH'
    manifest = json.loads((release / 'source-manifest.json').read_text())
    assert manifest['commit'] == commit, 'MANIFEST_COMMIT_MISMATCH'
    assert manifest['environment'] == environment, 'MANIFEST_ENVIRONMENT_MISMATCH'
    assert manifest['source_branch'] == {'preview': 'main', 'develop': 'dev'}[environment], 'MANIFEST_BRANCH_MISMATCH'
    for name in ['code/frontend/dist/index.html', 'code/assistant-runtime/dist/index.js']:
        path = release / name
        assert path.is_file() and path.stat().st_size > 0, 'ARTIFACT_MISSING_' + name
    for name, relative in [('uploads', 'uploads'), ('parser_data', 'cache/parser-data')]:
        target, link = data / relative, release / 'code/backend' / name
        assert target.is_dir(), 'PERSISTENT_TARGET_MISSING_' + name
        if require_marker:
            assert link.is_symlink() and link.resolve(strict=True) == target.resolve(strict=True), 'PERSISTENT_LINK_MISMATCH_' + name
        elif link.is_symlink():
            assert link.resolve(strict=True) == target.resolve(strict=True), 'PERSISTENT_LINK_MISMATCH_' + name
        else:
            assert not link.exists(), 'PERSISTENT_LINK_COLLISION_' + name
    if require_marker:
        assert (release / '.hbcn-release-ready').read_text().strip() == commit, 'READY_MARKER_MISMATCH'
        ready = json.loads((release / 'code/frontend/dist/release.json').read_text())
        assert ready['commit'] == commit and ready['environment'] == environment, 'PUBLIC_RELEASE_IDENTITY_MISMATCH'
    return manifest


def finalize_stage(release, data, commit, environment):
    release, data = Path(release), Path(data)
    # Validate both destinations before making either link; never overwrite an entity.
    manifest = inspect_release(release, data, commit, environment, require_marker=False)
    for name, relative in [('uploads', 'uploads'), ('parser_data', 'cache/parser-data')]:
        link = release / 'code/backend' / name
        if not link.is_symlink():
            link.symlink_to((data / relative).resolve(strict=True), target_is_directory=True)
    ready = {'environment': environment, 'source_branch': manifest['source_branch'], 'commit': commit,
             'components': {name: commit for name in ['frontend', 'backend', 'worker', 'runtime', 'rag']},
             'built_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
             'full_business_acceptance': False}
    atomic_write(release / 'code/frontend/dist/release.json', json.dumps(ready, indent=2) + '\n')
    # Marker is the last write; readers never infer readiness from a partial JSON/link write.
    atomic_write(release / '.hbcn-release-ready', commit + '\n')
    inspect_release(release, data, commit, environment)
    return ready
