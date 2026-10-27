"""Frozen 102-proposition C1 evaluation; labels are read only AFTER inference.

Mechanical predicates below reproduce the legacy dataset's definitions (not a
claim of full production-rule coverage). No reference answer is a rule input.
Results contain ids and traces only; no document fields or credentials.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.business_review.c1 import C1Client, Question, decide
from app.config import settings

RULES = {"R36", "R44", "R46", "R48", "R50", "R61", "R75", "R76", "R77", "R78", "R78b", "R41", "EXIST", "R43"}
ROOT = Path(__file__).resolve().parents[3]
DATASETS = [ROOT / "docs/business-review" / name for name in (
    "真实材料判定测试集-第8-10套.json", "真实材料语义判定测试集-第8-10套.json")]


def parse_state(state):
    result, doc = {}, None
    for line in state.splitlines():
        title = re.fullmatch(r"【(.+?)】", line.strip())
        if title:
            doc = title[1]
            result[doc] = {}
        elif doc and "：" in line:
            k, v = line.strip().split("：", 1)
            result[doc][k] = v.strip()
    return result


def mechanical(rule, state, proposition):
    docs = parse_state(state)
    def get(doc, field):
        v = docs.get(doc, {}).get(field)
        if v is None or v == "": raise ValueError("missing_input")
        return v
    def dec(doc, field): return Decimal(get(doc, field).replace(",", ""))
    def norm(v): return re.sub(r"[\s\-–—]", "", v).upper()
    def kg(value, unit):
        u = unit.lower()
        if u in ("mt", "t", "吨"): return value * 1000
        if u in ("kg", "千克"): return value
        raise ValueError("unknown_unit")
    c, i, customs, dd, p = "商业合同", "形式发票", "报关单", "提款指令", "支付指令"
    try:
        if rule == "R46": return norm(get(c,"合同号码")) == norm(get(i,"对应合同号"))
        if rule == "R48": return norm(get(customs,"合同协议号")) in {norm(get(c,"合同号码")), norm(get(i,"发票号码"))}
        if rule == "R50": return norm(get("运单","提单号")) == norm(get(customs,"提单号"))
        if rule == "R44": return get(dd,"贷款支付账号") == get(p,"支付账号")
        if rule == "R36": return bool(re.fullmatch(r"[0-9]{12}",get(dd,"贷款支付账号")))
        if rule == "R76": return dec(c,"合同总金额") >= dec(i,"发票总金额")
        if rule == "R75": return dec(p,"金额") <= dec(i,"发票总金额")
        if rule == "R41": return dec(p,"金额") >= dec(dd,"提款金额")
        if rule == "R77": return kg(dec(i,"货物数量"),get(i,"数量单位")) <= kg(dec(customs,"数量"),get(customs,"数量单位")) + Decimal('.001')
        if rule == "R78":
            a = dec(i,"货物单价") / kg(Decimal(1),get(i,"单价单位"))
            b = dec(customs,"单价") / kg(Decimal(1),get(customs,"单价单位"))
            return abs(a-b) <= Decimal('.02')
        if rule == "R78b": return abs(dec(c,"货物单价")-dec(i,"货物单价")) <= Decimal('.005')
        if rule == "R61": return get(c,"合同日期") <= get(i,"发票日期") and get(c,"合同日期") <= get(customs,"报关日期")
        if rule == "R43": return bool(docs.get(p,{}).get("金额") and docs.get(p,{}).get("金额大写"))
        if rule == "EXIST":
            field = "贷款用途" if "贷款用途" in proposition else "借款人名称"
            return bool(docs.get(dd,{}).get(field))
    except (ValueError, ArithmeticError):
        return None
    return None


def make_client():
    return C1Client(settings.BUSINESS_REVIEW_JEV_BASE_URL,settings.BUSINESS_REVIEW_JEV_API_KEY.get_secret_value(),
        settings.BUSINESS_REVIEW_LLM_BASE_URL,settings.BUSINESS_REVIEW_LLM_API_KEY.get_secret_value(),
        timeout=settings.BUSINESS_REVIEW_C1_TIMEOUT)


def run_group(state, questions):
    client = make_client()
    try:
        result = decide(state, questions, client)
        return result, client.calls
    finally:
        client.close()


def summarize(report):
    auto=[x for x in report['items'] if x['value'] is not None]
    report['summary']={'n':len(report['items']),'auto':len(auto),'correct':sum(x['correct'] for x in auto),
        'accuracy_auto':sum(x['correct'] for x in auto)/len(auto) if auto else None,
        'human':len(report['items'])-len(auto),'stages':dict(Counter(x['stage'] for x in report['items'])),
        'calls':dict(Counter(x['model_requested'] for x in report['calls'])),
        'errors':[x['id'] for x in auto if not x['correct']],
        'request_seconds_sum':round(sum(x['seconds'] for x in report['calls']),3)}


def repair_glm(source, output, workers):
    report=json.loads(Path(source).read_text(encoding='utf-8'))
    report['initial_summary']=dict(report.get('summary',{}))
    report['repair_source_sha256']=hashlib.sha256(Path(source).read_bytes()).hexdigest()
    report['repair_reason']='GLM endpoint requires enable_thinking=true; resume only HTTP-400 GLM branches'
    inputs={}
    for di,path in enumerate(DATASETS):
        for n,item in enumerate(json.loads(path.read_text(encoding='utf-8'))['items']):
            inputs[f'd{di}-r{n:03d}']=item
    groups=defaultdict(list)
    for row in report['items']:
        if row['stage']=='human' and row.get('trace') and row['trace'][-1].get('model_requested')=='glm-5.3' and row['trace'][-1].get('error')=='http_400':
            item=inputs[row['uid']]
            groups[item['state']].append(Question(row['uid'],item['proposition']))
    def call(state,questions):
        client=make_client()
        try:
            answers,trace=client.llm('glm-5.3',state,questions)
            return answers,trace
        finally:client.close()
    start=time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures=[pool.submit(call,state,qs) for state,qs in groups.items()]
        for n,f in enumerate(as_completed(futures),1):
            answers,trace=f.result();report['calls'].append(trace)
            for row in report['items']:
                if row['uid'] not in answers:continue
                value=answers[row['uid']]
                row['glm']=value;row['value']=value;row['stage']='glm' if value is not None else 'human'
                row['reason']='GLM复核' if value is not None else 'GLM仍无有效答案，待人工'
                row['trace'].append(trace)
                row['correct']=value==row['expected'] if value is not None else None
            print(f'GLM repair {n}/{len(futures)}',flush=True)
            summarize(report)
            Path(output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    report['repair_wall_seconds']=round(time.perf_counter()-start,3)
    Path(output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report['summary'],ensure_ascii=True),flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',required=True)
    parser.add_argument('--workers',type=int,default=2,choices=[1,2,3])
    parser.add_argument('--repair-glm-from')
    args=parser.parse_args()
    if args.repair_glm_from:
        repair_glm(args.repair_glm_from,args.output,args.workers)
        return
    items, predictions, groups = [], {}, defaultdict(list)
    for dataset_index,path in enumerate(DATASETS):
        for n, item in enumerate(json.loads(path.read_text(encoding='utf-8'))['items']):
            # Keep reference fields only for post-inference scoring.
            uid=f'd{dataset_index}-r{n:03d}'
            items.append((uid,item))
            if dataset_index == 0 and item['rule'] in RULES:
                value=mechanical(item['rule'],item['state'],item['proposition'])
                predictions[uid]={'value':value,'stage':'rule' if value is not None else 'human', 'reason':'computed_from_state'}
            else:
                groups[item['state']].append(Question(uid,item['proposition']))
    report={'created_at':datetime.now(timezone.utc).isoformat(),'mode':'live_api',
        'datasets':[{'name':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in DATASETS],
        'ocr_calls':0,'retries':0,'concurrency':args.workers,'calls':[],'items':[]}
    start=time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(run_group,state,questions) for state,questions in groups.items()]
        for n,future in enumerate(as_completed(futures),1):
            result,calls=future.result()
            for uid,row in result['items'].items():
                predictions[uid]={**row,'input_sha256':result['input_sha256']}
            report['calls'].extend(calls)
            # Checkpoint contains no raw materials. Never overwrite the source datasets.
            report['predictions_checkpoint']=predictions
            Path(args.output).parent.mkdir(parents=True,exist_ok=True)
            Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
            print(f'completed state groups {n}/{len(futures)}',flush=True)
    report.pop('predictions_checkpoint',None)
    # Reference answers first used here, after every model decision is frozen.
    for uid,item in items:
        prediction=predictions[uid]
        report['items'].append({'uid':uid,'id':item['id'],'set':item['set'],'rule':item['rule'],
            'expected':item['expect'],**prediction,
            'correct':prediction['value']==item['expect'] if prediction['value'] is not None else None})
    auto=[x for x in report['items'] if x['value'] is not None]
    report['summary']={'n':len(items),'auto':len(auto),'correct':sum(x['correct'] for x in auto),
        'accuracy_auto':sum(x['correct'] for x in auto)/len(auto) if auto else None,
        'human':len(items)-len(auto),'stages':dict(Counter(x['stage'] for x in report['items'])),
        'calls':dict(Counter(x['model_requested'] for x in report['calls'])),
        'errors':[x['id'] for x in auto if not x['correct']],
        'wall_seconds':round(time.perf_counter()-start,3),
        'request_seconds_sum':round(sum(x['seconds'] for x in report['calls']),3)}
    Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report['summary'],ensure_ascii=True),flush=True)


if __name__=='__main__': main()
