"""Recount frozen legacy outputs without network or oracle rule predictions."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from evaluate_c1 import RULES, mechanical


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--infra-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    sources=[args.infra_root/'05q_真实材料逐条结果.json',args.infra_root/'05s_语义题逐条结果.json']
    rows,counts=[],Counter()
    for di,path in enumerate(sources):
        dataset=json.loads(path.read_text(encoding='utf-8'))
        for n,item in enumerate(dataset['items']):
            record=dataset['records'][item['id']]
            if di==0 and item['rule'] in RULES:
                value=mechanical(item['rule'],item['state'],item['proposition']);stage='rule'
            else:
                counts['jev']+=1
                p=record.get('p_jev');value=None;stage='human'
                if type(p) in (int,float) and 0<=p<=1:
                    if p>=.9 or p<=.1:
                        value=p>=.5;stage='jev'
                    else:
                        counts['deepseek']+=1
                        ds={'yes':True,'no':False}.get(record.get('ans_ds'))
                        if ds is not None and ds==(p>=.5):
                            value=ds;stage='deepseek_agreement'
                        else:
                            counts['glm']+=1
                            if di==0 and record.get('p_glm') is not None:value=record['p_glm']>=.5
                            else:value={'yes':True,'no':False}.get(record.get('ans_glm'))
                            stage='glm' if value is not None else 'human'
            rows.append({'uid':f'd{di}-r{n:03d}','id':item['id'],'stage':stage,'value':value,
                'expected':item['expect'],'correct':value==item['expect'] if value is not None else None})
    auto=[x for x in rows if x['value'] is not None]
    result={'mode':'offline_frozen_outputs','ocr_calls':0,'model_calls':0,
        'sources':[{'name':p.name,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in sources],
        'summary':{'n':len(rows),'auto':len(auto),'correct':sum(x['correct'] for x in auto),
            'human':len(rows)-len(auto),'accuracy_auto':sum(x['correct'] for x in auto)/len(auto),
            'stages':dict(Counter(x['stage'] for x in rows)),'routing_model_items':dict(counts),
            'errors':[x['id'] for x in auto if not x['correct']]},'items':rows}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result['summary'],ensure_ascii=True))


if __name__=='__main__':main()
