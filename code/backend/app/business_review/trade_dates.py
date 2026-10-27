"""T04 date checks for one explicitly linked trade, not a general clause parser.

Each fixed comparison remains independent of the clause judgment. Missing facts
never establish absence of terms; calendar months are not converted to 90 days.
"""
from __future__ import annotations

from dateutil.relativedelta import relativedelta

from .rules import BL, CD, CT, DD, IV, ORDER, PAY, Check, FactsUnavailable, identifier, iso_date, norm


def text(c, doc, key):
    value=c.get(doc,key)
    if not isinstance(value,str) or not value.strip():
        raise FactsUnavailable(f"{doc.doc_code}.{key} 须为核实的非空文本")
    return value


def trade_link(c, ct, doc):
    contract=identifier(text(c,ct,"contract_no"))
    if not contract:raise FactsUnavailable("合同号尚未核实")
    if doc.type_code in {IV,ORDER,BL}:
        if identifier(text(c,doc,"contract_no"))!=contract:
            raise FactsUnavailable(f"{doc.doc_code} 合同号未对应，不能串用日期")
        for key in ("buyer","seller"):
            if norm(text(c,ct,key))!=norm(text(c,doc,key)):
                raise FactsUnavailable(f"{doc.doc_code} {key} 主体未对应，需核读名称及别名依据")
    elif doc.type_code==CD:
        ref=identifier(text(c,doc,"contract_no"))
        if ref==contract:return
        # The V2 source permits a declaration's agreement number to match an
        # order/invoice number. Only documents linked to this trade qualify.
        for kind,key in ((ORDER,"order_no"),(IV,"invoice_no")):
            for source in c.all(kind):
                mark=len(c.evidence)
                try:
                    trade_link(c,ct,source)
                    if ref==identifier(text(c,source,key)):return
                except (FactsUnavailable,ValueError):pass
                del c.evidence[mark:]
        raise FactsUnavailable(f"{doc.doc_code} 未对应本合同或已关联的订单、发票编号，不能比较日期")
    elif doc.type_code==DD:
        if norm(text(c,ct,"buyer"))!=norm(text(c,doc,"borrower")):
            raise FactsUnavailable("提款借款人与本合同买方未对应，不能套用账期")
    elif doc.type_code==PAY:
        if (norm(text(c,ct,"buyer"))!=norm(text(c,doc,"remitter_name"))
                or norm(text(c,ct,"seller"))!=norm(text(c,doc,"payee"))):
            raise FactsUnavailable(f"{doc.doc_code} 汇款人或收款人与本交易未对应，不能串用日期")


def payment_link(c,pay,dd):
    if norm(text(c,pay,"remitter_name"))!=norm(text(c,dd,"borrower")):
        raise FactsUnavailable(f"{pay.doc_code} 汇款人与本次提款借款人未对应")


def deadline_core(c):
    ct,dd=c.one(CT),c.one(DD)
    trade_link(c,ct,dd)
    invoices=c.all(IV)
    if not invoices:raise FactsUnavailable("缺少本交易发票，不能确定最早开票日期")
    dates=[]
    sources=[ct,*c.all(ORDER),*invoices]
    absent=True
    for source in sources:
        if source is not ct:trade_link(c,ct,source)
        from .trade_terms import require_scope
        require_scope(c,source)
        if source.type_code==IV:dates.append(iso_date(c.get(source,"date")))
        if source.fields.get("payment_terms") in (None,""):
            if source.sources.get("payment_terms"):c.evidence.append(source.sources["payment_terms"])
            if c.get(source,"payment_terms_absence_checked") is not True:
                raise FactsUnavailable(f"{source.doc_code} 未约定支付条款须单独核读，标记须为布尔真")
            verification=source.sources["payment_terms_absence_checked"].verification
            if verification!="reviewer" and not (c.snapshot.allow_gold and verification=="gold_manual"):
                raise FactsUnavailable(f"{source.doc_code} 未约定支付条款不能由OCR自报确认")
        else:
            text(c,source,"payment_terms")
            absent=False
    return ct,dd,min(dates),iso_date(c.get(dd,"drawdown_date")),absent


def complete_timing(c,core):
    ct,dd,_,_,_=core
    iso_date(c.get(ct,"date"));iso_date(c.get(dd,"date"))
    keys={ORDER:"date",IV:"date",BL:"shipment_date",CD:"date",PAY:"payment_date"}
    if not c.all(PAY):raise FactsUnavailable("缺少支付指令及其付款日期，不能完整研判条款时序")
    for doc in c.snapshot.documents:
        if doc.type_code not in keys:continue
        trade_link(c,ct,doc)
        if doc.type_code==PAY:payment_link(c,doc,dd)
        iso_date(c.get(doc,keys[doc.type_code]))


def timing_refs(snapshot):
    c=Check(snapshot)
    try:complete_timing(c,deadline_core(c))
    except (FactsUnavailable,ValueError):return None
    return {e.ref for e in c.evidence if not (e.field=="payment_terms" and e.value in (None,""))}


def evaluate_dates(c):
    def deadline():
        core=deadline_core(c)
        _,_,earliest,drawdown,absent=core
        if absent and drawdown>=earliest:
            limit=earliest+relativedelta(months=3)
            c.add("T04","pass" if drawdown<=limit else "fail",
                f"已逐份核读合同/订单/发票未约定支付条款；最早发票 {earliest}，"
                f"提款 {drawdown}；3个日历月截止日 {limit}（月底按目标月末，不按90天）")
        else:
            complete_timing(c,core)
            c.add("T04","pending","完整支付条款与交易日期需研判：解释约定的时序、期限及协商条件；"
                "仅在无期限要求或协商时采用最早发票起3个日历月，不能按关键词或部分日期放行","semantic")
    c.run("T04",deadline)
    c.results[-1].name="提款账期与条款时序"

    def part(suffix,name,check):
        start=len(c.results)
        c.run("T04",check)
        for finding in c.results[start:]:
            finding.id="T04:"+suffix;finding.name=name

    for doc in c.snapshot.documents:
        if doc.type_code not in {ORDER,BL,CD,IV,PAY,DD}:continue
        def contract_date(doc=doc):
            ct=c.one(CT);trade_link(c,ct,doc)
            key="shipment_date" if doc.type_code==BL else "payment_date" if doc.type_code==PAY else "date"
            c.compare("T04",iso_date(c.get(ct,"date")),iso_date(c.get(doc,key)),lambda a,b:a<=b,
                f"合同日期应不晚于 {doc.doc_code}.{key}")
        part("contract:"+doc.doc_code,f"合同日期与 {doc.doc_code} 日期",contract_date)
    pays=c.all(PAY)
    def payment_date(pay):
        dd=c.one(DD)
        if pay is None:raise FactsUnavailable("缺少支付指令，不能核对付款日")
        ct=c.one(CT);trade_link(c,ct,dd);trade_link(c,ct,pay)
        payment_link(c,pay,dd)
        c.compare("T04",iso_date(c.get(pay,"payment_date")),iso_date(c.get(dd,"drawdown_date")),
            lambda a,b:a<=b,f"{pay.doc_code}付款日期应不晚于提款日")
    for pay in pays or [None]:
        part("payment:"+(pay.doc_code if pay else "missing"),"付款日不晚于提款日"+(f" · {pay.doc_code}" if pay else ""),
            lambda pay=pay:payment_date(pay))
