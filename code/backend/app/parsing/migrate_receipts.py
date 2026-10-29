"""Explicit legacy evidence import. Never used by API reads or worker scheduling.

python -m app.parsing.migrate_receipts SOURCE --report REPORT [--apply]
Without --apply only inspect the source; historical files are always read-only.
"""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from . import jobs


def inspect_receipt(path):
    path=Path(path)
    raw=path.read_bytes()
    receipt=json.loads(raw)
    run_id=receipt['id']
    jobs._validate_run_id(run_id)
    if path.stem!=run_id or type(receipt.get('owner_id')) is not int or receipt['owner_id']<=0:
        raise ValueError('LEGACY_RECEIPT_IDENTITY_INVALID')
    if receipt.get('state')!='completed':
        return receipt,None,hashlib.sha256(raw).hexdigest()
    result=receipt.get('result')
    if not isinstance(result,dict) or not isinstance(result.get('documents'),list) or not result['documents']:
        raise ValueError('LEGACY_COMPLETED_RESULT_MISSING')
    if result.get('parse_run_id') not in (None,run_id):
        raise ValueError('LEGACY_RESULT_IDENTITY_MISMATCH')
    uploads=[]
    for document in result['documents']:
        digest=document.get('source_sha256')
        if not isinstance(digest,str) or len(digest)!=64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('LEGACY_ORIGINAL_DIGEST_MISSING')
        uploads.append(dict(filename=document['source_filename'],pdf_url=document['pdf_file'],
            type_code=document['type_code'],source_sha256=digest))
    return receipt,uploads,hashlib.sha256(raw).hexdigest()


def import_receipt(path):
    """Adopt one proven completed parse, preserving its original ID and result."""
    receipt,uploads,source_digest=inspect_receipt(path)
    if uploads is None:
        raise ValueError('LEGACY_UNFINISHED_REQUIRES_EXPLICIT_RECOVERY')
    # Validate available original bytes before accepting historical identity.
    from .cache import file_digest
    for item in uploads:
        original=jobs._material_path(item['pdf_url'])
        if not original.is_file() or file_digest(original)!=item['source_sha256']:
            raise ValueError('LEGACY_ORIGINAL_UNAVAILABLE_OR_CHANGED')
    with jobs._sessions()() as db:
        from ..models import ExecutionRequest
        existing=db.get(ExecutionRequest,receipt['id'])
        if existing:
            provenance=existing.payload.get('legacy_receipt') or {}
            if provenance.get('sha256')!=source_digest:
                raise ValueError('LEGACY_RECEIPT_ALREADY_BOUND_DIFFERENT_SOURCE')
        row=jobs._service().import_completed_execution(db,execution_id=receipt['id'],
            owner_id=receipt['owner_id'],stage='parse',batch_id=receipt['id'],
            input_version=jobs.material_version(uploads),result=deepcopy(receipt['result']),
            payload={'uploads':uploads,'create_task':bool(receipt.get('create_task')),
                'filenames':[item['filename'] for item in uploads],
                'legacy_receipt':{'filename':Path(path).name,'sha256':source_digest,
                    'created_at':receipt.get('created_at'),'imported_at':jobs.now()}})
        run_id=row.id
        db.commit()
    return run_id


def migrate(source,*,apply=False):
    report={'applied':bool(apply),'source':str(Path(source).resolve()),'records':[]}
    for path in sorted(Path(source).glob('*.json')):
        record={'filename':path.name}
        try:
            receipt,uploads,digest=inspect_receipt(path)
            record.update(id=receipt['id'],owner_id=receipt['owner_id'],
                legacy_state=receipt.get('state'),source_sha256=digest)
            if uploads is None:
                record.update(action='not_imported',reason='LEGACY_UNFINISHED_REQUIRES_EXPLICIT_RECOVERY')
            else:
                if apply:
                    import_receipt(path)
                record.update(action='imported' if apply else 'eligible_completed',documents=len(uploads))
        except Exception as exc:
            # Never put business values, provider responses or credentials in reports.
            reason=str(exc)
            record.update(action='error',exception_type=type(exc).__name__,
                reason=reason if reason.startswith('LEGACY_') and reason.replace('_','').isalnum()
                else 'LEGACY_RECEIPT_READ_OR_IMPORT_FAILED')
        report['records'].append(record)
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('--report',required=True,type=Path)
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    if not args.source.is_dir():
        parser.error('Source must be an existing legacy receipt directory')
    if args.report.resolve().parent==args.source.resolve():
        parser.error('Report must be outside the legacy receipt directory')
    report=migrate(args.source,apply=args.apply)
    args.report.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    counts={key:sum(r['action']==key for r in report['records'])
        for key in ('eligible_completed','imported','not_imported','error')}
    print(json.dumps(counts))
    return 1 if counts['error'] or counts['not_imported'] else 0


if __name__=='__main__':
    raise SystemExit(main())
