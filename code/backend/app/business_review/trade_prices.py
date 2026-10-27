"""T10 adaptation of current receipt-bound rows; never infer a pricing basis."""
from collections import Counter
from decimal import Decimal
import re

from ..parsing.normalization import normalize_unit
from .trade_goods import META, goods_rows, goods_cell, _description


def row_mode(*docs):
    return any('line_items' in d.fields or META in d.fields for d in docs)


def price(value, basis):
    from .rules import money
    number=money(value)
    unit=normalize_unit(basis)
    if unit=='kg':
        t=number.as_tuple()
        number=Decimal((t.sign,t.digits,t.exponent+3))
        unit='MT'
    return number,unit


def basis(check, doc):
    from .rules import FactsUnavailable
    currency=check.get(doc,'currency')
    tax=check.get(doc,'tax_basis')
    unit=normalize_unit(check.get(doc,'price_unit'))
    if not isinstance(currency,str) or not re.fullmatch('[A-Z]{3}',currency):
        raise FactsUnavailable('计价币种须为明确的三字母币种')
    if tax not in {'inclusive','exclusive'}:
        raise FactsUnavailable('含税/不含税口径未明确')
    return currency,tax,unit


def row_price(check, doc, row, declared):
    from .rules import FactsUnavailable
    currency,_,unit=declared
    if goods_cell(check,doc,row,'currency')!=currency:
        raise FactsUnavailable('商品行币种与单据计价币种不一致')
    # The current parser contract has a quantity unit and a document pricing
    # basis, but no per-row denominator. Do not guess per-100 or mixed bases.
    if normalize_unit(goods_cell(check,doc,row,'unit'))!=unit:
        raise FactsUnavailable('商品行单位与明确计价单位不一致，需核实逐行计价基准')
    return price(goods_cell(check,doc,row,'unit_price'),unit)


def scalar_observation(check, upper, invoice):
    """Keep verified observations useful while complete row scope is unavailable."""
    from .rules import FactsUnavailable
    try:
        a,unit=price(check.get(upper,'unit_price'),check.get(upper,'price_unit'))
        b,other=price(check.get(invoice,'unit_price'),check.get(invoice,'price_unit'))
        currency=check.get(upper,'currency')
        if check.get(invoice,'currency')==currency and unit==other:
            return f'观察到{upper.doc_code} {a:f} / 发票 {b:f} {currency}/{unit}；'
    except (FactsUnavailable,ValueError):pass
    return ''


def compare_prices(check, upper, invoice):
    from .rules import FactsUnavailable
    from .trade_terms import require_scope
    if not row_mode(upper,invoice):return False
    observation=scalar_observation(check,upper,invoice)
    try:
        limits,requested=goods_rows(check,upper),goods_rows(check,invoice)
        left,right=basis(check,upper),basis(check,invoice)
        if left[:2]!=right[:2]:raise FactsUnavailable('币种或含税/不含税口径不同，不能直接比较单价')
        floating=False
        if upper.type_code in {'COMMERCIAL_CONTRACT','COMMERCIAL_ORDER'}:
            require_scope(check,upper)
            floating=check.get(upper,'floating_price')
            if not isinstance(floating,bool):raise FactsUnavailable('完整单价条款尚未核实是否浮动')
        if floating:
            clause=check.get(upper,'floating_price_clause')
            if not isinstance(clause,str) or not clause.strip():raise FactsUnavailable('缺少完整浮动单价条款')
            # Show the clause. Semantic processing may proceed only with the
            # complete per-item context independently checked by pricing_refs.
            check.add('T10','pending',observation+'浮动单价条款：'+clause+'；须逐商品确认适用范围','semantic')
            return True
    except (FactsUnavailable,ValueError) as exc:
        check.add('T10','pending',observation+str(exc),'facts')
        return True
    names=[_description(r['value']['description']) for r in limits]
    wanted=[_description(r['value']['description']) for r in requested]
    counts,wanted_counts=Counter(names),Counter(wanted)
    by_name={name:r for name,r in zip(names,limits) if counts[name]==1}
    base=list(check.evidence);start=len(check.results)
    for index,row in enumerate(requested):
        def item():
            check.evidence.extend(base)
            description=goods_cell(check,invoice,row,'description')
            key=_description(description)
            if counts[key]!=1 or wanted_counts[key]!=1:
                raise FactsUnavailable(f'商品“{description}”缺少唯一对应；不按行号或相似词配价')
            other=by_name[key]
            goods_cell(check,upper,other,'description')
            a,unit=row_price(check,upper,other,left)
            b,other_unit=row_price(check,invoice,row,right)
            if unit!=other_unit:raise FactsUnavailable('逐商品计价维度不同，不能推算件重或卷重')
            reason=f'商品“{description}”：{upper.doc_code} {a:f} / 发票 {b:f} {left[0]}/{unit}；税基 {left[1]}'
            if a==b:check.add('T10','pass',reason)
            elif upper.type_code=='CUSTOMS_DECLARATION':
                check.add('T10','pending',reason+'；需核实原始精度、取整口径，不擅设误差阈值','facts')
            else:check.add('T10','fail',reason+'；固定单价不一致')
        check.run('T10',item,suffix=f':item:{index}')
    children=check.results[start:];del check.results[start:]
    check.evidence=base+[e for child in children for e in child.evidence]
    failed=sum(f.status=='fail' for f in children)
    pending=sum(f.status=='pending' for f in children)
    status='fail' if failed else 'pending' if pending else 'pass'
    check.add('T10',status,f'逐商品单价核对：{len(children)}项，固定价差异 {failed}，待核实 {pending}',
              'facts' if status=='pending' else 'none')
    check.results.extend(children)
    return True


def pricing_refs(snapshot):
    """All current row prices and clauses, or abstain; never only the first row."""
    from .rules import Check, FactsUnavailable, identifier
    from .trade_terms import require_scope
    check=Check(snapshot)
    try:
        ct,iv=check.pair()
        require_scope(check,ct)
        floating=check.get(ct,'floating_price')
        if not isinstance(floating,bool):return None
        has_floating=floating
        if floating:
            clause=check.get(ct,'floating_price_clause')
            if not isinstance(clause,str) or not clause.strip():return None
        left,right=basis(check,ct),basis(check,iv)
        if left[:2]!=right[:2]:return None
        for doc,declared in ((ct,left),(iv,right)):
            for row in goods_rows(check,doc):
                goods_cell(check,doc,row,'description')
                row_price(check,doc,row,declared)
        for order in check.all('COMMERCIAL_ORDER'):
            if identifier(check.get(order,'contract_no'))!=identifier(check.get(ct,'contract_no')):return None
            require_scope(check,order)
            floating=check.get(order,'floating_price')
            if not isinstance(floating,bool):return None
            has_floating=has_floating or floating
            if floating:
                clause=check.get(order,'floating_price_clause')
                if not isinstance(clause,str) or not clause.strip():return None
            declared=basis(check,order)
            if declared[:2]!=right[:2]:return None
            for row in goods_rows(check,order):
                goods_cell(check,order,row,'description')
                row_price(check,order,row,declared)
        return {e.ref for e in check.evidence} if has_floating else None
    except (FactsUnavailable,ValueError):return None
