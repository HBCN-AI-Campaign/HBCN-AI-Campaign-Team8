"""Rotate explicitly listed existing demo credentials; never create accounts or grants.

The private JSON plan and receipt stay outside Git. Native accounts use the original
password-change API. Legacy Team8 has no password-change endpoint, so an exact-ID
transaction uses its existing bcrypt hash and checks the old password first.
"""
import argparse
import json
import os
from pathlib import Path


def save(path, data):
    path = Path(path)
    temp = path.with_name(path.name + '.pending')
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(temp, path)


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def rotate_legacy(target, plan, save_plan):
    import bcrypt
    import psycopg2
    from psycopg2 import sql
    with psycopg2.connect(target['dsn'], connect_timeout=5) as db:
        with db.cursor() as q:
            table = sql.Identifier(target['schema'], 'users')
            q.execute(sql.SQL('SELECT id,role,hashed_password FROM {} WHERE username=%s FOR UPDATE').format(table), (target['username'],))
            row = q.fetchone()
            assert row is not None and str(row[1]) == target['role'], 'IDENTITY_MISMATCH'
            if not bcrypt.checkpw(target['new_password'].encode(), row[2].encode()):
                assert bcrypt.checkpw(target['old_password'].encode(), row[2].encode()), 'OLD_PASSWORD_MISMATCH'
                digest = bcrypt.hashpw(target['new_password'].encode(), bcrypt.gensalt()).decode()
                q.execute(sql.SQL('UPDATE {} SET hashed_password=%s WHERE id=%s AND hashed_password=%s').format(table), (digest, row[0], row[2]))
                assert q.rowcount == 1, 'EXACT_ACCOUNT_UPDATE_FAILED'
            target['account_id'] = row[0]
    target['done'] = True
    save_plan()


def rotate_native(target, plan, save_plan):
    import httpx
    with httpx.Client(base_url=target['base_url'], trust_env=False, timeout=30) as c:
        session = c.get('/api/auth/session'); session.raise_for_status()
        csrf = session.json()['csrf']
        headers = {'origin': target['origin'], 'x-csrf-token': csrf}
        login = c.post('/api/auth/login', headers=headers, json={'username': target['username'], 'password': target['old_password']})
        login.raise_for_status()
        before = login.json()
        headers['x-csrf-token'] = before['csrf']
        changed = c.post('/api/auth/password/change', headers=headers, json={'currentPassword': target['old_password'], 'newPassword': target['new_password']})
        changed.raise_for_status()
        target['done'] = True
        target['account_id'] = before['user']['accountId']
        save_plan()  # Persist completion before any verification can fail.
        session = c.get('/api/auth/session'); session.raise_for_status()
        headers['x-csrf-token'] = session.json()['csrf']
        logged = c.post('/api/auth/login', headers=headers, json={'username': target['username'], 'password': target['new_password']})
        logged.raise_for_status()
        after = logged.json()
        assert after['user']['accountId'] == before['user']['accountId'], 'ACCOUNT_CHANGED'
        assert after['user']['personId'] == before['user']['personId'], 'PERSON_CHANGED'
        assert sorted(after['allowed_actions']) == sorted(before['allowed_actions']), 'PERMISSIONS_CHANGED'
        headers['x-csrf-token'] = after['csrf']
        c.post('/api/auth/logout', headers=headers, json={}).raise_for_status()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('private_plan')
    args = parser.parse_args()
    plan = read(args.private_plan)
    save_plan = lambda: save(args.private_plan, plan)
    for target in plan['targets']:
        if target.get('done'):
            continue
        (rotate_legacy if target['kind'] == 'legacy' else rotate_native)(target, plan, save_plan)
    replacements = {(t['username'], t['old_password']): t['new_password'] for t in plan['targets'] if t.get('done')}
    def replace(value):
        if isinstance(value, dict):
            pair = (value.get('username'), value.get('password'))
            if pair in replacements:
                value['password'] = replacements[pair]
            for child in value.values():
                replace(child)
        elif isinstance(value, list):
            for child in value:
                replace(child)
    for path in plan['private_files']:
        value = read(path)
        replace(value)
        save(path, value)
    receipt = {'completed': all(t.get('done') for t in plan['targets']),
               'accounts': [{'kind': t['kind'], 'account_id': t.get('account_id'), 'done': t.get('done', False)} for t in plan['targets']],
               'private_files_synchronized': len(plan['private_files']), 'accounts_created': 0, 'grants_changed': 0,
               'business_data_changed': False, 'passwords_printed': False}
    save(plan['receipt'], receipt)
    print(json.dumps(receipt))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps({'completed': False, 'error_type': type(exc).__name__, 'details': 'Private plan retained; no secret output.'}))
        raise SystemExit(1)
