"""Explicit bounded live complex-row probe. No OCR calls or service changes.

Use pre-rendered, hash-bound authorized images and independently fixed gold.
One Qwen call each for limits, terms and goods; one SDK call per document.
All receipts and disposable databases must be outside this repository.
"""
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sqlite3
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from app.assistant_business import run_business_analysis
from app.parsing.config import ParserSettings, APPROVED_SEMANTIC_MODEL, APPROVED_VISION_MODEL
from app.parsing.contracts import Page
from app.parsing.invoice_items import extract_invoice_items
from app.parsing.normalization import compact
from app.parsing.pipeline import resolve_parse_fields
from app.parsing.providers import OpenAICompatibleVisionProvider
from app.parsing.structured import extract_structures
from app.parsing.terms import extract_terms
from verify_image_fallback_live import persist


def write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_saved(folder,gold_path):
    """Independent read-only DB verification; never executes OCR/models/SDK."""
    report=json.loads((folder/'report.json').read_text(encoding='utf-8'))
    gold=json.loads(gold_path.read_text(encoding='utf-8'))
    result=json.loads((folder/'resolved.json').read_text(encoding='utf-8'))
    fields={f['key']:f for d in result['documents'] for f in d['fields']}
    limits=fields['facility_limits'].get('value') or []
    checks=deepcopy(report['checks'])
    # Decimal representation differences (60000000 vs 60000000.00) are not
    # extraction errors. Preserve the original report and rescore without calls.
    checks['aggregate_present']=any('aggregate' in compact(r.get('facility_name','')) and
        Decimal(r.get('amount','0'))==Decimal('60000000') for r in limits)
    checks['limits_correct']=bool(limits) and all(Decimal(r.get('amount','0'))==Decimal('60000000')
        and r.get('currency')=='USD' for r in limits)
    db_checks={}
    for code,keys in [('FOL1',['facility_limits','facility_terms']),('CT1',['line_items'])]:
        connection=sqlite3.connect('file:'+(folder/(code+'.db')).as_posix()+'?mode=ro',uri=True)
        try:
            raw,boxes=connection.execute('SELECT fields,field_sources FROM documents WHERE doc_code=?',(code,)).fetchone()
            saved=json.loads(raw);boxes=json.loads(boxes)
        finally:connection.close()
        for key in keys:
            machine=saved['_parsing_current']['fields'][key]['machine']
            evidence=[s for row in machine.get('row_results',[]) for cell in row.get('cells',{}).values()
                      for s in cell.get('sources',[])]
            db_checks[code+':'+key]=dict(value_matches=saved.get(key)==fields[key].get('value'),
                needs_review=machine.get('verification_status')=='needs_review',
                row_evidence_retained=machine.get('row_results')==fields[key].get('row_results'),
                image_evidence=bool(evidence) and all(s.get('method')=='vision_image' and len(s.get('image_sha256',''))==64 for s in evidence),
                no_fake_boxes=key not in boxes and all(s.get('bbox') is None for s in evidence))
    final=dict(report,checks=checks,independent_database_checks=db_checks,
               scoring_note='Numeric amount comparison corrected offline to Decimal; original report and model outputs unchanged; zero additional calls.',
               gold_unchanged_after_scoring=digest(gold_path)==report['gold_sha256'])
    final['passed']=(all(checks.values()) and all(all(c.values()) for c in db_checks.values())
        and not report['field_resolution_errors'] and report.get('code_unchanged')
        and report.get('gold_unchanged') and final['gold_unchanged_after_scoring'])
    write(folder/'independently-verified-report.json',final)
    print(json.dumps(dict(passed=final['passed'],checks=checks,database=db_checks),ensure_ascii=False))


class Recorded:
    def __init__(self,provider,folder):self.provider=provider;self.folder=folder;self.calls=[]

    def extract_records(self,pages,spec,*,focus_page):
        event=dict(key=spec['key'],pages=[p.number for p in pages],focus_page=focus_page,
                   image_sha256=[hashlib.sha256(p.image).hexdigest() for p in pages],status='started')
        self.calls.append(event);write(self.folder/'vision-calls.json',self.calls)
        start=time.monotonic()
        try:
            response=self.provider.extract_records(pages,spec,focus_page=focus_page)
            event.update(status='completed',usage=self.provider.last_usage)
            write(self.folder/(spec['key']+'-raw.json'),response)
            return response
        except Exception as exc:
            event.update(status='failed',exception_type=type(exc).__name__);raise
        finally:
            event['seconds']=round(time.monotonic()-start,3)
            write(self.folder/'vision-calls.json',self.calls)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest',required=True);parser.add_argument('--gold',required=True)
    parser.add_argument('--output',required=True);parser.add_argument('--live',action='store_true')
    parser.add_argument('--verify-saved',action='store_true')
    args=parser.parse_args()
    folder=Path(args.output).resolve();repo=Path(__file__).resolve().parents[3]
    if folder.is_relative_to(repo):raise ValueError('LIVE_OUTPUT_MUST_BE_OUTSIDE_REPOSITORY')
    if args.verify_saved:
        verify_saved(folder,Path(args.gold));return
    if not args.live:parser.error('live execution requires --live; use --verify-saved for read-only scoring')
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'attempt-started.json').open('x',encoding='utf-8') as f:
        json.dump(dict(started_at=datetime.now(timezone.utc).isoformat()),f)
    manifest=json.loads(Path(args.manifest).read_text(encoding='utf-8'))
    gold_path=Path(args.gold);gold_sha=digest(gold_path)
    for item in manifest.values():
        if digest(Path(item['source']))!=item['source_sha256']:raise ValueError('SOURCE_HASH_MISMATCH')
        for image in item['images']:
            if digest(Path(image['path']))!=image['sha256']:raise ValueError('IMAGE_HASH_MISMATCH')
    cfg=ParserSettings(vision_image_enabled=True,vision_model=APPROVED_VISION_MODEL,
        semantic_model=APPROVED_SEMANTIC_MODEL,max_structure_calls=3,max_terms_calls=1,
        max_vision_pages_per_call=2,result_cache_enabled=False)
    provider=OpenAICompatibleVisionProvider(cfg)
    model=Recorded(provider,folder)
    report=dict(head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
                gold_sha256=gold_sha,ocr_live_calls=0,ocr_pages_uploaded=0,cases={})
    paths=[Path('app/parsing')/name for name in ['providers.py','records.py','structured.py','terms.py','invoice_items.py','pipeline.py']]
    report['code_hashes']={str(p):digest(p) for p in paths}
    try:
        def pages(key):
            return [Page(i['page'],i['width'],i['height'],Path(i['path']).read_bytes(),[])
                    for i in manifest[key]['images']]
        class LimitOnly:
            # Isolate the registered facility_limits task without paying for
            # unrelated borrower/allocation tasks in this representative-page probe.
            def extract_records(self,pages,spec,*,focus_page):
                if spec['key']!='facility_limits':return dict(records=[],complete=True)
                return model.extract_records(pages,spec,focus_page=focus_page)
        structures,structure_attempts=extract_structures(pages('limits'),LimitOnly(),cfg,lambda **kw:None)
        limits=next(f for f in structures if f['key']=='facility_limits')
        terms,terms_attempts=extract_terms(pages('terms'),model,cfg,lambda **kw:None)
        goods,goods_attempts=extract_invoice_items(pages('goods'),model,cfg,lambda **kw:None,
            numbered=False,scope_issues=['NATIVE_TABLE_SCOPE_NOT_CONFIRMED'])
        documents=[]
        for key,type_code,fields in [('limits','FACILITY_LETTER',[limits,terms]),('goods','COMMERCIAL_CONTRACT',[goods])]:
            item=manifest[key]
            documents.append(dict(doc_code='FOL1' if key=='limits' else 'CT1',type_code=type_code,
                source_sha256=item['source_sha256'],pdf_file=item['source'],source_filename=Path(item['source']).name,
                page_count=item['total_pages'],fields=fields,pages=[],issues=[]))
        write(folder/'extracted.json',dict(documents=documents,attempts=structure_attempts+terms_attempts+goods_attempts))
        sdk_calls=[]
        def sdk(operation,payload):
            index=len(sdk_calls)+1;start=time.monotonic()
            write(folder/f'sdk-{index}-payload.json',payload)
            response=run_business_analysis(operation,payload)
            sdk_calls.append(dict(seconds=round(time.monotonic()-start,3),error=response.get('error'),
                                 model_trace=response.get('model_trace'),items=len(payload['items'])))
            write(folder/f'sdk-{index}-response.json',response);write(folder/'sdk-calls.json',sdk_calls)
            return response
        result=resolve_parse_fields(dict(parse_run_id='bounded-structure-live',documents=documents),sdk)
        write(folder/'resolved.json',result)
        for doc in result['documents']:
            saved=persist(doc,result['field_resolution'],folder/(doc['doc_code']+'.db'))
            write(folder/(doc['doc_code']+'-persisted.json'),saved)
        gold=json.loads(gold_path.read_text(encoding='utf-8'))
        fields={f['key']:f for d in result['documents'] for f in d['fields']}
        limit_values=fields['facility_limits'].get('value') or []
        term_values=fields['facility_terms'].get('value') or []
        goods_values=fields['line_items'].get('value') or []
        checks={
            'facility_rows':len(limit_values)==gold['facility_count'],
            'aggregate_present':any('aggregate' in compact(r.get('facility_name','')) and Decimal(r.get('amount','0'))==Decimal('60000000') for r in limit_values),
            'limits_correct':bool(limit_values) and all(Decimal(r.get('amount','0'))==Decimal('60000000') and r.get('currency')=='USD' for r in limit_values),
            'goods_row_count':len(goods_values)==1,
            'goods_columns':bool(goods_values) and all(goods_values[0].get(k)==v for k,v in gold['goods'].items()),
            'no_invented_line_number':bool(goods_values) and goods_values[0].get('line_no') is None,
            'term_headings':all(any(r.get('clause_heading')==h for r in term_values) for h in gold['term_headings']),
            'cross_page_default_text':any(r.get('clause_heading')=='Default Interest' and
                compact(gold['default_interest_continuation']) in compact(r.get('clause_text','')) for r in term_values),
        }
        for key in ('facility_limits','facility_terms','line_items'):
            f=fields[key]
            checks[key+'_sdk_applied']=bool(f.get('ai_resolution_applied'))
            checks[key+'_needs_review']=f.get('verification_status')=='needs_review'
            checks[key+'_no_fake_location']=f.get('source') is None and all(ref.get('bbox') is None for ref in f.get('evidence_refs') or [])
        report.update(checks=checks,field_resolution_errors=result['field_resolution']['errors'],
                      sdk_calls=sdk_calls,vision_calls=model.calls,
                      gold_unchanged=digest(gold_path)==gold_sha,
                      code_unchanged=all(digest(Path(p))==sha for p,sha in report['code_hashes'].items()))
        write(folder/'report.json',report)
        print(json.dumps(dict(checks=checks,errors=len(report['field_resolution_errors'])),ensure_ascii=False),flush=True)
    finally:provider.close()


if __name__=='__main__':main()
