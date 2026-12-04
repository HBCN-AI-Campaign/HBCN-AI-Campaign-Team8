"""Compare saved finding facts only; this is not a historical document snapshot."""
from collections import Counter

FIELDS = ('status', 'reason', 'risk_level')

def compare_runs(before, after):
    def index(run):
        rows = run.findings or []
        keys = [(r.get('finding_id'), r.get('rule_id'), r.get('subject_id')) for r in rows if isinstance(r, dict)]
        counts = Counter(keys)
        valid = {k:r for k,r in zip(keys, (r for r in rows if isinstance(r, dict)))
                 if k[0] and k[1] and counts[k] == 1}
        return valid, len(rows)-len(valid)
    old, old_unknown = index(before)
    new, new_unknown = index(after)
    changes=[]
    for key in sorted(old.keys() | new.keys(), key=lambda k: tuple(str(v or '') for v in k)):
        a,b=old.get(key),new.get(key)
        # Missing/duplicate identities in either run prevent claiming additions or removals.
        if (a is None or b is None) and (old_unknown or new_unknown):
            continue
        fields = {f:{'before':a.get(f) if a else None,'after':b.get(f) if b else None}
                  for f in FIELDS if a is None or b is None or a.get(f)!=b.get(f)}
        if fields:
            changes.append({'finding_id':key[0], 'rule_id':key[1], 'subject_id':key[2],
                'kind':'added' if a is None else 'removed' if b is None else 'changed', 'fields':fields})
    return {'before_run_id':before.id,'after_run_id':after.id,'changes':changes,
            'unmatched_before':old_unknown,'unmatched_after':new_unknown,
            'scope':'仅比较已保存审核项的状态、理由和风险；不含历史原件快照或变化原因。'}
