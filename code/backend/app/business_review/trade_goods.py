"""Receipt-bound goods rows for T09; no inferred matching or scalar rollups."""
from collections import Counter
from copy import deepcopy
from decimal import Decimal

from ..parsing.records import PROVENANCE
from ..parsing.normalization import normalize_unit
from .facility import _cell_evidence
from .goods_review import normalize_goods_row,project_reviewed_goods

META='_goods_quantity'
GOODS_DOCUMENTS={'COMMERCIAL_CONTRACT','COMMERCIAL_ORDER','PROFORMA_INVOICE','WAYBILL','CUSTOMS_DECLARATION'}


def project_goods(snapshot, receipts, reviews=None):
    """Publish server-owned row cells. Client underscore fields never reach here."""
    originals={d['doc_code']:d for d in receipts}
    for doc in snapshot.documents:
        for key in list(doc.fields):
            if key.startswith('_records.line_items['):
                doc.fields.pop(key)
                doc.sources.pop(key,None)
        if doc.doc_code in (reviews or {}):
            project_reviewed_goods(doc,reviews[doc.doc_code])
            continue
        original=originals.get(doc.doc_code,{})
        fields=[f for f in original.get('fields',[]) if f.get('key')=='line_items']
        if 'line_items' not in doc.fields and not fields and doc.type_code not in GOODS_DOCUMENTS:continue
        meta=dict(status='needs_review',issues=[],rows=[])
        doc.fields[META]=meta
        try:
            if len(fields)!=1:raise ValueError('缺少唯一的当前货物明细解析回执')
            field=fields[0]
            proof=doc.sources.get('line_items')
            if (not doc.file_sha256 or not doc.page_count or original.get('source_sha256')!=doc.file_sha256
                or not proof or not proof.usable() or proof.value!=doc.fields.get('line_items')
                or field.get('status')!='accepted' or field.get('issues')
                or field.get('value')!=doc.fields.get('line_items')):
                raise ValueError('货物明细集合尚未获当前原件及可信回执支持')
            rows=field.get('row_results')
            if not isinstance(rows,list) or not rows or len(rows)>200:
                raise ValueError('缺少完整的逐行、逐格货物来源')
            published=[];values=[]
            for index,row in enumerate(rows):
                if not isinstance(row,dict) or row.get('status')!='accepted' or row.get('issues'):
                    raise ValueError('存在未核实的货物明细行')
                value=normalize_goods_row(row.get('value'))
                cells=row.get('cells')
                if not isinstance(cells,dict):raise ValueError('缺少货物逐格来源')
                refs={};evidence=[]
                for column,cell_value in value.items():
                    if column in PROVENANCE:continue
                    parts=_cell_evidence(doc,'line_items',index,column,cells.get(column),cell_value)
                    if not parts or any(not 1<=e.page<=doc.page_count for e in parts):
                        raise ValueError('货物明细来源缺失、低可信或超出原件页数')
                    refs[column]=[e.ref for e in parts];evidence.extend(parts)
                values.append(value)
                published.append(dict(value=value,refs=refs,evidence=evidence))
            if values!=[normalize_goods_row(value) for value in field['value']]:
                raise ValueError('逐行结果与当前货物明细集合不一致')
            # Only publish after all rows are validated. No clean-row selection
            # can silently turn a partly unknown collection into a full pass.
            for row in published:
                for proof in row.pop('evidence'):
                    key=proof.ref[len(doc.doc_code)+1:]
                    doc.fields[key]=proof.value
                    doc.sources[key]=proof.model_copy(update={'field':key})
            meta.update(status='ready',rows=published,collection=deepcopy(field['value']))
        except (ValueError,KeyError,TypeError) as exc:
            meta['issues']=[str(exc)]


def _description(value):
    from .rules import norm
    if not isinstance(value,str) or not value.strip():raise ValueError('货品说明缺失')
    # Keep punctuation, grades and digits. Layout whitespace is not a product ID.
    return ' '.join(norm(value).split())


def _quantity(value,unit):
    from .rules import money
    number=money(value)
    canonical=normalize_unit(unit)
    if canonical=='MT':
        # Decimal tuple construction shifts metric exponent exactly, independent
        # of the ambient precision. No float, rounding or inferred piece weight.
        t=number.as_tuple()
        number=Decimal((t.sign,t.digits,t.exponent+3))
        canonical='kg'
    return number,canonical


def goods_rows(check, doc):
    from .rules import FactsUnavailable
    current=check.get(doc,'line_items')
    meta=doc.fields.get(META)
    if not isinstance(meta,dict) or meta.get('status')!='ready' or meta.get('collection')!=current:
        issues=(meta or {}).get('issues',[]) if isinstance(meta,dict) else []
        raise FactsUnavailable(f'{doc.doc_code}逐行货物范围或来源未核实；'+('；'.join(issues) or '需要当前逐格回执'))
    return meta['rows']


def goods_cell(check, doc, row, key):
    from .rules import FactsUnavailable
    refs=row['refs'].get(key,[])
    if not refs:raise FactsUnavailable(f'{doc.doc_code}商品{key}缺少逐格来源')
    for ref in refs:
        field=ref[len(doc.doc_code)+1:]
        if check.get(doc,field)!=row['value'][key]:
            raise FactsUnavailable('货物明细值与当前逐格来源不一致')
    return row['value'][key]


def compare_quantities(check, upper, invoice):
    """True means row-aware scope handled this comparison, including unknowns."""
    from .rules import FactsUnavailable
    if not any('line_items' in d.fields or META in d.fields for d in (upper,invoice)):
        return False
    limits,requested=goods_rows(check,upper),goods_rows(check,invoice)
    base=list(check.evidence)
    names=[_description(r['value']['description']) for r in limits]
    wanted=[_description(r['value']['description']) for r in requested]
    counts,wanted_counts=Counter(names),Counter(wanted)
    by_name={name:r for name,r in zip(names,limits) if counts[name]==1}
    def cell(doc,row,key):return goods_cell(check,doc,row,key)
    start=len(check.results)
    for index,row in enumerate(requested):
        def item():
            check.evidence.extend(base)
            description=cell(invoice,row,'description')
            key=_description(description)
            if wanted_counts[key]!=1 or counts[key]!=1:
                raise FactsUnavailable(f'商品“{description}”缺少唯一对应；不按行号、位置、相似词或汇总量分配')
            other=by_name[key]
            cell(upper,other,'description')
            amount,unit=_quantity(cell(invoice,row,'quantity'),cell(invoice,row,'unit'))
            limit,other_unit=_quantity(cell(upper,other,'quantity'),cell(upper,other,'unit'))
            if unit!=other_unit:raise FactsUnavailable(f'商品“{description}”计量维度不同，不能按重量推算件数或卷数')
            check.add('T09','pass' if amount<=limit else 'fail',
                f'商品“{description}”：发票数量 {amount:f} {unit} / {upper.doc_code}数量 {limit:f} {unit}')
        check.run('T09',item,suffix=f':item:{index}')
    children=check.results[start:]
    del check.results[start:]
    check.evidence=base+[e for child in children for e in child.evidence]
    failed=sum(f.status=='fail' for f in children)
    pending=sum(f.status=='pending' for f in children)
    status='fail' if failed else 'pending' if pending else 'pass'
    check.add('T09',status,f'逐商品数量核对：{len(children)}项，超量 {failed}，待核实 {pending}；不以汇总数量抵消单项差异',
              'facts' if status=='pending' else 'none')
    check.results.extend(children)
    return True
