"""Seller-name consistency across the provided trade set, not identity lookup."""
from .rules import FactsUnavailable, norm


def seller_context(check):
    # Multiple independent trades need explicit allocations; never choose the
    # first contract, invoice or payment and silently omit the others.
    contract=check.one('COMMERCIAL_CONTRACT')
    invoice=check.one('PROFORMA_INVOICE')
    payment=check.one('PAYMENT_INSTRUCTION')
    parties=[(contract,'seller'),(invoice,'seller'),
             *[(doc,'seller') for doc in check.snapshot.documents
               if doc.type_code in {'COMMERCIAL_ORDER','WAYBILL'}],(payment,'payee')]
    observations=[];names=[];unknown=[]
    for doc,key in parties:
        try:
            value=check.get(doc,key)
            if not isinstance(value,str) or not value.strip():
                raise FactsUnavailable(f'{doc.doc_code}.{key} 须为明确名称文本')
            names.append(value)
            observations.append(f'{doc.doc_code}'+('收款人' if key=='payee' else '卖方/发货人')+'：'+value)
        except (FactsUnavailable,ValueError) as exc:unknown.append(str(exc))
    return names,observations,unknown


def compare_sellers(check):
    names,observations,unknown=seller_context(check)
    reason='；'.join([*observations,*unknown])
    if unknown:check.add('T05','pending','卖方及收款人仍缺已核实名称；'+reason,'facts')
    elif len({norm(value) for value in names})!=1:
        check.add('T05','pending','名称不同，需核对语言、别名及实际主体；'+reason,'semantic')
    else:
        check.add('T05','pass','合同、发票及已提供订单/运单的名称与收款人一致；'+reason)


def seller_refs(snapshot):
    from .rules import Check
    check=Check(snapshot)
    try:
        _,_,unknown=seller_context(check)
        return None if unknown else {e.ref for e in check.evidence}
    except (FactsUnavailable,ValueError):return None
