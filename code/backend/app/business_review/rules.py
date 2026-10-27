"""Conservative, field-based adapters for the HSBC checklist, not a generic rules DSL.

Missing/ambiguous/unimplemented facts remain pending. No rule depends on filenames
or fixture pack numbers. Decimal comparisons never convert missing data into zero.
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation

from .catalog import CATALOG, INDEX, SOURCE_FILE
from .contracts import Evidence, Finding, ReviewDocument as Document, Snapshot

FOL = "FACILITY_LETTER"
DD = "DRAWDOWN_INSTRUCTION"
PAY = "PAYMENT_INSTRUCTION"
CT = "COMMERCIAL_CONTRACT"
ORDER = "COMMERCIAL_ORDER"
IV = "PROFORMA_INVOICE"
BL = "WAYBILL"
CD = "CUSTOMS_DECLARATION"

# Whole-field literals only. A clause containing "T/T" may also prohibit it or
# make it conditional; free prose must go through evidence-bound interpretation.
ALLOWED_PAYMENT_METHODS = {"转账", "银行转账", "现金", "tt", "t/t", "cash", "bank transfer", "telegraphic transfer"}
OTHER_PAYMENT_METHODS = {"信用证", "l/c", "lc", "letter of credit", "d/p", "d/a", "承兑汇票"}


def norm(value) -> str:
    return unicodedata.normalize("NFKC", str(value or "")).strip().casefold()


def identifier(value) -> str:
    # Keep all letters/digits; remove layout whitespace and normalize hyphens only.
    return re.sub(r"[\s\-–—]+", "", norm(value))


def account_number(value) -> str:
    if not isinstance(value,str):raise ValueError("收款账号须为保留前导零的文本")
    canonical=re.sub(r"[\s-]+","",unicodedata.normalize("NFKC",value)).upper()
    if not re.fullmatch(r"[A-Z0-9]+",canonical):
        raise ValueError("收款账号含未确认的字符或格式，需核对原件")
    return canonical


def money(value) -> Decimal:
    if value is None or isinstance(value, bool):
        raise ValueError("金额缺失或类型不符")
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", text):
        raise ValueError("金额格式不明确")
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation as exc:
        raise ValueError("金额无效") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError("金额必须是有限正数")
    return number


def iso_date(value) -> date:
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
        raise ValueError("日期需要明确为 YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("日期需要明确为 YYYY-MM-DD") from exc


def unit_factor(unit) -> Decimal:
    u = norm(unit)
    if u in {"mt", "t", "tonne", "吨", "公吨"}:
        return Decimal(1)
    if u in {"kg", "千克", "公斤"}:
        return Decimal(1000)
    raise ValueError("未知或缺少计量单位")


class FactsUnavailable(ValueError):
    pass


class Check:
    def __init__(self, snapshot: Snapshot):
        self.snapshot = snapshot
        self.results: list[Finding] = []
        self.evidence: list[Evidence] = []

    def all(self, kind: str) -> list[Document]:
        return [d for d in self.snapshot.documents if d.type_code == kind]

    def one(self, kind: str) -> Document:
        docs = self.all(kind)
        if len(docs) != 1:
            raise FactsUnavailable(f"需要唯一的{kind}，当前为{len(docs)}份；请明确对应交易")
        return docs[0]

    def get(self, doc: Document, key: str):
        value = doc.fields.get(key)
        ev = doc.sources.get(key)
        if ev:
            self.evidence.append(ev)
        if value is None or value == "" or value == []:
            raise FactsUnavailable(f"{doc.doc_code}.{key} 缺失，需补充或核对原件")
        if not ev or ev.value != value or not ev.usable(allow_gold=self.snapshot.allow_gold):
            raise FactsUnavailable(f"{doc.doc_code}.{key} 来源或识别可信度不足，需核对原件")
        return value

    def add(self, rid: str, status: str, reason: str, route: str = "none", suffix: str = ""):
        _, name, group, cell, _ = INDEX[rid]
        unique = {ev.ref: ev for ev in self.evidence}
        self.results.append(Finding(id=rid + suffix, rule_id=rid, name=name, group=group,
                                    rule_source=f"{SOURCE_FILE} / {cell}", status=status,
                                    reason=reason, route=route, evidence=list(unique.values())))

    def run(self, rid: str, func, *, suffix: str = ""):
        self.evidence = []
        start = len(self.results)
        try:
            func()
        except (FactsUnavailable, ValueError) as exc:
            self.add(rid, "pending", str(exc), "facts")
        for finding in self.results[start:]:
            finding.id += suffix

    def compare(self, rid: str, left, right, op, description: str):
        self.add(rid, "pass" if op(left, right) else "fail", f"{description}：{left} / {right}")

    def exact(self, rid: str, d1: Document, k1: str, d2: Document, k2: str, *, optional=False):
        if optional and d1.fields.get(k1) in (None, "", "NA", "N/A"):
            # Absence is not a reliable observation if the document has not been parsed.
            self.checked_optional(d1)
            self.add(rid, "not_applicable", f"原件已核对，{k1} 为可选空值")
            return
        a, b = self.get(d1, k1), self.get(d2, k2)
        if norm(a) == norm(b):
            self.add(rid, "pass", f"两侧一致：{a}")
        else:
            self.add(rid, "pending", f"两侧不同：{a} / {b}；需确认别名、语言和条款含义", "semantic")

    def checked_optional(self, doc: Document):
        if self.get(doc,"optional_fields_checked") is not True:
            raise FactsUnavailable(f"{doc.doc_code} 可选项尚未明确核读完成；标记须为布尔真")

    def facility_scope(self, fol: Document, dd: Document):
        context=self.snapshot.facility_assessment
        if context is not None:
            self.evidence.extend(context.evidence)
            if context.status!="ready":
                raise FactsUnavailable("本次提款的授信关联未核实，不能套用全函币种、利息期或支付门槛")
        elif norm(self.get(fol,"borrower"))!=norm(self.get(dd,"borrower")):
            raise FactsUnavailable("借款主体未对应，不能使用其他主体的授信条件")
        if norm(self.get(fol,"facility"))!=norm(self.get(dd,"facility")):
            raise FactsUnavailable("授信品种未对应，不能使用其他品种的授信条件")
        if dd.fields.get("tranche") in (None,"","NA","N/A"):
            self.checked_optional(dd)
        elif norm(self.get(fol,"tranche"))!=norm(self.get(dd,"tranche")):
            raise FactsUnavailable("授信段未对应，不能使用其他段的授信条件")

    def pair(self) -> tuple[Document, Document]:
        # A single contract-invoice pair is explicit scope. Multi-contract allocation is not guessed.
        a, b = self.one(CT), self.one(IV)
        if identifier(self.get(a, "contract_no")) != identifier(self.get(b, "contract_no")):
            raise FactsUnavailable("合同与发票编号未关联，先处理编号差异，再比较同交易金额/数量/单价")
        return a, b


def evaluate(snapshot: Snapshot) -> list[Finding]:
    c = Check(snapshot)

    def simple(rid, t1, k1, t2, k2, optional=False):
        c.run(rid, lambda: c.exact(rid, c.one(t1), k1, c.one(t2), k2, optional=optional))

    simple("A02", DD, "lender_branch", FOL, "lender_branch")
    simple("A03", DD, "facility_letter_date", FOL, "date")
    c.run("A04", lambda: c.compare("A04", iso_date(c.get(c.one(DD), "drawdown_date")), snapshot.business_date,
                                    lambda a,b:a>=b, "提款日不早于业务日期"))
    simple("A05", DD, "tranche", FOL, "tranche", True)
    simple("A06", DD, "facility", FOL, "facility")

    def currency():
        fol, dd = c.one(FOL), c.one(DD)
        from .facility_terms import has_terms, require_scope, require_refs
        if has_terms(snapshot):
            terms=require_scope(c)
            require_refs(c,terms.clauses.get('utilization',[]))
            allowed=terms.permitted_currencies
        else:
            c.facility_scope(fol,dd)
            allowed = c.get(fol, "allowed_currencies")
        cc = c.get(dd, "currency")
        if not isinstance(allowed, list) or not allowed or not all(re.fullmatch("[A-Z]{3}", str(x)) for x in allowed):
            raise FactsUnavailable("授信允许币种必须是经核对的明确币种列表；任意协商币种条款需另行确认")
        if not re.fullmatch("[A-Z]{3}", str(cc)):
            raise FactsUnavailable("提款币种需明确为三位币种代码")
        c.add("A07", "pass" if cc in allowed else "fail", f"提款币种 {cc}；授信允许 {allowed}")
    c.run("A07", currency)

    def limit():
        dd, fol = c.one(DD), c.one(FOL)
        context=snapshot.facility_assessment
        if context is not None:
            c.evidence.extend(context.evidence)
            for key in ("borrower","facility","currency","amount"):c.get(dd,key)
            if context.status!="ready":
                raise FactsUnavailable("本次提款与FOL主体分配尚未核实："+"；".join(context.issues or ["缺少唯一对应关系"]))
            if context.limit_currency!=c.get(dd,"currency"):
                raise FactsUnavailable("已关联主体额度仍跨币种，需日期、来源及折算依据")
            c.compare("A08",money(c.get(dd,"amount")),money(context.limit_amount),lambda a,b:a<=b,
                f"对应借款人 {context.borrower} / {context.facility} 的 {context.limit_currency} 名义分配额度（非实时可用余额）")
            return
        if c.get(dd,"currency") != c.get(fol,"limit_currency"):
            raise FactsUnavailable("授信限额与提款币种不同，需带日期/来源的折算或对应授信段")
        # Same facility and tranche must be established before applying its limit.
        for key in ("borrower", "facility", "tranche"):
            if norm(c.get(dd,key)) != norm(c.get(fol,key)):
                raise FactsUnavailable("需明确对应授信和授信段，不能取其他段额度")
        c.compare("A08", money(c.get(dd,"amount")), money(c.get(fol,"limit_amount")), lambda a,b:a<=b,
                  "提款不超对应授信额度（非实时可用余额证明）")
    c.run("A08", limit)

    def interest():
        dd, fol = c.one(DD), c.one(FOL)
        if dd.fields.get("interest_period") in (None,"","NA","N/A"):
            c.checked_optional(dd)
            c.add("A09","not_applicable","原件已核对，利息期为空且可选")
            return
        from .facility_terms import has_terms, scoped_refs, require_refs
        if has_terms(snapshot):
            refs=scoped_refs(snapshot,'A09')
            if not refs:raise FactsUnavailable('所选授信的完整普通利息条款及适用关系未核实；贷款期限不能当利息期')
            require_refs(c,refs)
            c.add('A09','pending','根据所选授信的完整普通利息条款核对利息期；不能从贷款期限推定','semantic')
            return
        c.facility_scope(fol,dd)
        p, allowed = c.get(dd,"interest_period"), c.get(fol,"interest_periods")
        if not isinstance(allowed,list):
            raise FactsUnavailable("需要经核对的利息期列表或协商条款")
        c.add("A09", "pass" if p in allowed else "pending", f"利息期 {p}；允许 {allowed}", "none" if p in allowed else "semantic")
    c.run("A09",interest)

    def account():
        value = str(c.get(c.one(DD), "payment_account"))
        ok = bool(re.fullmatch(r"(?:\d{12}|\d{3}-\d{6}-\d{3})",value))
        c.add("A13", "pass" if ok else "fail", "放款账号须为12位数字，或 xxx-xxxxxx-xxx")
    c.run("A13",account)

    def entrusted():
        dd, fol = c.one(DD), c.one(FOL)
        from .facility_terms import has_terms, scoped_refs, require_refs
        if has_terms(snapshot):
            refs=scoped_refs(snapshot,'A14')
            if not refs:raise FactsUnavailable('所选授信的支付条件及适用关系未核实；不能套用全函受托支付门槛')
            require_refs(c,refs)
            c.add('A14','pending','根据所选授信完整支付条件核对金额、币种及放款方式','semantic')
            return
        c.facility_scope(fol,dd)
        method = c.get(dd,"disbursement_method")
        cc, tc = c.get(dd,"currency"), c.get(fol,"disbursement_threshold_currency")
        if cc != tc:
            raise FactsUnavailable("受托支付限额跨币种，需权威汇率")
        amount, threshold = money(c.get(dd,"amount")), money(c.get(fol,"disbursement_threshold"))
        ok = amount<=threshold or norm(method) in {"银行受托支付","disbursement by the bank"}
        c.add("A14","pass" if ok else "fail",f"金额 {amount}；限额 {threshold}；支付方式 {method}")
    c.run("A14",entrusted)

    def coverage():
        dd, payments = c.one(DD), c.all(PAY)
        if not payments: raise FactsUnavailable("缺少支付指令")
        hashes=[p.file_sha256 for p in payments if p.file_sha256]
        if len(hashes)!=len(set(hashes)):
            raise FactsUnavailable("存在相同原件的重复支付指令，需去重或核对交易编号，不能重复累计")
        currency = c.get(dd,"currency")
        if not re.fullmatch("[A-Z]{3}",str(currency)):
            raise FactsUnavailable("提款币种需明确为三位代码")
        amounts=[]
        for p in payments:
            if c.get(p,"currency") != currency:
                c.add("B01","pending","支付与提款跨币种，需指定日期和权威来源的汇率，不直接加总", "external")
                return
            amounts.append(money(c.get(p,"amount")))
        total, drawdown = sum(amounts, Decimal(0)), money(c.get(dd,"amount"))
        c.compare("B01",total,drawdown,lambda a,b:a>=b,f"{currency} 支付合计应覆盖提款")
    c.run("B01",coverage)

    def funding_account():
        dd, pays = c.one(DD),c.all(PAY)
        if not pays: raise FactsUnavailable("缺少支付指令")
        value = identifier(c.get(dd,"payment_account")).replace("-", "")
        matches = [identifier(c.get(p,"debit_account" if "debit_account" in p.fields else "payment_account"))==value for p in pays]
        c.add("B03","pass" if all(matches) else "fail","比较提款放款账户与每份支付扣款账户，不比较收款人账户")
    c.run("B03",funding_account)

    def borrower():
        fol,pays=c.one(FOL),c.all(PAY)
        if not pays:raise FactsUnavailable("缺少支付指令")
        name=c.get(fol,"borrower")
        remitters=[c.get(p,"remitter_name") for p in pays]
        ok=all(norm(v)==norm(name) for v in remitters)
        c.add("C01","pass" if ok else "pending",f"借款人 {name}；汇款人 {remitters}；法定别名或集团关系须另行确认", "none" if ok else "semantic")
    c.run("C01",borrower)

    def links():
        ct=c.one(CT)
        contract=identifier(c.get(ct,"contract_no"))
        refs={contract:[ct.sources["contract_no"]]}
        unresolved=[]
        targets=[d for d in snapshot.documents if d.type_code in {ORDER,IV,BL}]
        if not targets:raise FactsUnavailable("没有可核对的支持材料编号")
        for d in targets:
            c.evidence=[ct.sources["contract_no"]]
            try:
                ref=identifier(c.get(d,"contract_no"))
                c.add("T01","pass" if ref==contract else "fail",f"{d.doc_code}合同号 {ref}；商业合同 {contract}",suffix=f":{d.doc_code}")
            except FactsUnavailable as exc:
                c.add("T01","pending",str(exc),"facts",suffix=f":{d.doc_code}")
            for key in ("order_no","invoice_no"):
                if d.fields.get(key):
                    try:
                        ref=identifier(c.get(d,key))
                        refs.setdefault(ref,[]).append(d.sources[key])
                    except FactsUnavailable:
                        # An optional uncertain reference must not suppress the
                        # remaining documents or become a definite mismatch.
                        unresolved.append(f"{d.doc_code}.{key}")
        for d in c.all(CD):
            c.evidence=[ct.sources["contract_no"]]
            try:
                ref=identifier(c.get(d,"contract_no"))
                if ref in refs:
                    c.evidence.extend(refs[ref])
                    c.add("T01","pass",f"{d.doc_code}协议号 {ref}；匹配已核对的合同/订单/发票编号",suffix=f":{d.doc_code}")
                elif unresolved:
                    c.add("T01","pending",f"{d.doc_code}协议号 {ref} 未匹配已核对编号；辅助编号 {unresolved} 尚未核实，不能确定断链","facts",suffix=f":{d.doc_code}")
                else:
                    for evidence in refs.values():c.evidence.extend(evidence)
                    c.add("T01","fail",f"{d.doc_code}协议号 {ref}；允许的合同/订单/发票编号 {sorted(refs)}",suffix=f":{d.doc_code}")
            except FactsUnavailable as exc:
                c.add("T01","pending",str(exc),"facts",suffix=f":{d.doc_code}")
        orders=c.all(ORDER)
        if orders:
            valid_orders={identifier(c.get(o,"order_no")) for o in orders}
            for d in targets:
                if d.type_code in {IV,BL} and d.fields.get("order_no"):
                    ref=identifier(c.get(d,"order_no"))
                    c.add("T01","pass" if ref in valid_orders else "fail",f"{d.doc_code}订单号 {ref}；允许 {valid_orders}",suffix=f":order:{d.doc_code}")
    c.run("T01",links)
    simple("T02",BL,"bill_of_lading_no",CD,"bill_of_lading_no")

    def sellers():
        from .trade_parties import compare_sellers
        compare_sellers(c)
    c.run("T05",sellers)

    def same_currency(*docs):
        values=[c.get(d,"currency") for d in docs]
        if any(not isinstance(v,str) or not re.fullmatch(r"[A-Z]{3}",v) for v in values):
            raise FactsUnavailable("金额币种须为经核对的三位币种代码")
        if len(set(values))!=1:
            raise FactsUnavailable("贸易金额跨币种，需要统一计价基准")

    def same_supplier(ct,iv,payment=None,target=None):
        parties=[(ct,"seller"),(iv,"seller")]
        if payment is not None:parties.append((payment,"payee"))
        if target is not None and (target.type_code in {ORDER,BL} or "seller" in target.fields):
            parties.append((target,"seller"))
        values=[c.get(doc,key) for doc,key in parties]
        if any(not isinstance(v,str) or not v.strip() for v in values) or len({norm(v) for v in values})!=1:
            raise FactsUnavailable("供应商与收款人关联不明确，需先核实同一交易及名称对应")

    def payment_scope(ct,iv,target=None):
        pays=c.all(PAY)
        if len(pays)!=1:raise FactsUnavailable("需要唯一支付及明确金额分配，不能重复抵扣发票")
        p=pays[0]
        same_currency(ct,iv,p,*([target] if target is not None else []))
        same_supplier(ct,iv,p,target)
        return p

    def amounts():
        ct,iv=c.pair()
        same_currency(ct,iv)
        same_supplier(ct,iv)
        a,b=money(c.get(ct,"amount")),money(c.get(iv,"amount"))
        c.compare("T08",b,a,lambda a,b:a<=b,"同交易发票金额不超合同金额")
    c.run("T08",amounts)

    def invoice_payment():
        ct,iv=c.pair()
        p=payment_scope(ct,iv)
        paid,total=money(c.get(p,"amount")),money(c.get(iv,"amount"))
        c.compare("T08",paid,total,lambda a,b:a<=b,"同交易支付金额不超发票金额")
    c.run("T08",invoice_payment,suffix=":payment")

    def quantities():
        ct,iv=c.pair()
        from .trade_goods import compare_quantities
        if compare_quantities(c,ct,iv):return
        if norm(c.get(ct,"goods_or_service"))!=norm(c.get(iv,"goods_or_service")):
            raise FactsUnavailable("货品未匹配，不能比较汇总数量")
        q1=money(c.get(ct,"quantity"))/unit_factor(c.get(ct,"quantity_unit"))
        q2=money(c.get(iv,"quantity"))/unit_factor(c.get(iv,"quantity_unit"))
        c.compare("T09",q2,q1,lambda a,b:a<=b,"同合同发票数量不超合同数量，已换算为MT")
    c.run("T09",quantities)

    def prices():
        ct,iv=c.pair()
        from .trade_prices import compare_prices
        if compare_prices(c,ct,iv):return
        if c.get(ct,"currency")!=c.get(iv,"currency"):
            raise FactsUnavailable("单价币种不同")
        a=money(c.get(ct,"unit_price"))*unit_factor(c.get(ct,"price_unit"))
        b=money(c.get(iv,"unit_price"))*unit_factor(c.get(iv,"price_unit"))
        from .trade_terms import require_scope
        try:require_scope(c,ct)
        except FactsUnavailable as exc:
            c.add("T10","pending",f"观察到合同 {a} / 发票 {b} 每MT；{exc}","facts")
            return
        try:
            floating=c.get(ct,"floating_price")
        except FactsUnavailable:
            floating=None
        if not isinstance(floating,bool):
            c.add("T10","pending",f"观察到合同 {a} / 发票 {b} 每MT；需核对完整浮动价条款及税基", "facts")
            return
        if floating:
            c.add("T10","pending",f"合同 {a} / 发票 {b} 每MT；存在浮动价条款，需按条款确认", "semantic")
            return
        if norm(c.get(ct,"goods_or_service"))!=norm(c.get(iv,"goods_or_service")):
            c.add("T10","pending","货物含义待匹配，不能跨货品比单价", "semantic")
            return
        try:
            tax1,tax2=c.get(ct,"tax_basis"),c.get(iv,"tax_basis")
        except FactsUnavailable:
            c.add("T10","pending",f"观察到合同 {a} / 发票 {b} 每MT；税基未明确，需确认后定论", "facts")
            return
        if tax1 not in {"inclusive","exclusive"} or tax1!=tax2:
            c.add("T10","pending",f"观察到合同 {a} / 发票 {b} 每MT；税基不同或不明", "facts")
            return
        c.compare("T10",a,b,lambda a,b:a==b,"固定合同与发票单价，统一为每MT")
    c.run("T10",prices)

    # A pass for CT vs IV does not cover a provided order/customs/waybill.
    # Emit a separate finding for each provided support document, even if its
    # amount, units or linkage have not yet been extracted.
    for target in [d for d in snapshot.documents if d.type_code in {ORDER,CD,BL}]:
        for rid in ("T08","T09","T10"):
            start=len(c.results)
            def support_check():
                if rid=="T10" and target.type_code==BL:
                    c.add(rid,"not_applicable","V2 单价范围为合同、订单、报关单；运单金额和数量另核")
                    return
                ct,iv=c.pair()
                linked={identifier(c.get(ct,"contract_no"))}
                if iv.fields.get("invoice_no"):linked.add(identifier(c.get(iv,"invoice_no")))
                for order in c.all(ORDER):
                    if identifier(c.get(order,"contract_no"))==identifier(c.get(ct,"contract_no")):
                        linked.add(identifier(c.get(order,"order_no")))
                if identifier(c.get(target,"contract_no")) not in linked:
                    raise FactsUnavailable("支持材料与当前合同/发票未关联，先处理编号或交易归属")
                if rid=="T08":
                    p=payment_scope(ct,iv,target)
                    paid,total=money(c.get(p,"amount")),money(c.get(target,"amount"))
                    c.compare(rid,paid,total,lambda a,b:a<=b,"支付不超本支持单据金额")
                else:
                    if rid=='T09':
                        from .trade_goods import compare_quantities
                        if compare_quantities(c,target,iv):return
                    if rid=='T10':
                        from .trade_prices import compare_prices
                        if compare_prices(c,target,iv):return
                    if norm(c.get(iv,"goods_or_service"))!=norm(c.get(target,"goods_or_service")):
                        raise FactsUnavailable("支持材料货品未明确匹配，需逐行关联")
                    if rid=="T09":
                        a=money(c.get(iv,"quantity"))/unit_factor(c.get(iv,"quantity_unit"))
                        b=money(c.get(target,"quantity"))/unit_factor(c.get(target,"quantity_unit"))
                        c.compare(rid,a,b,lambda a,b:a<=b,"发票数量不超支持单据，统一为MT")
                    else:
                        if c.get(iv,"currency")!=c.get(target,"currency"):
                            raise FactsUnavailable("单价币种不同，需核定计价基准")
                        a=money(c.get(iv,"unit_price"))*unit_factor(c.get(iv,"price_unit"))
                        b=money(c.get(target,"unit_price"))*unit_factor(c.get(target,"price_unit"))
                        if target.type_code==ORDER:
                            from .trade_terms import require_scope
                            require_scope(c,target)
                            if c.get(target,"floating_price") is not False:
                                raise FactsUnavailable("订单浮动价条款需要展示并核实适用范围")
                        tax1,tax2=c.get(iv,"tax_basis"),c.get(target,"tax_basis")
                        if tax1 not in {"inclusive","exclusive"} or tax1!=tax2:
                            raise FactsUnavailable("税基未明确一致，不能比较单位价格")
                        if a==b:c.add(rid,"pass",f"同货品、币种和税基单价一致：{a} 每MT")
                        else:c.add(rid,"pending",f"单价 {a} / {b} 每MT；需核对原始精度、取整口径和条款，不擅自设误差阈值","facts")
            c.run(rid,support_check)
            for finding in c.results[start:]:
                finding.id=f"{rid}:{target.doc_code}"+finding.id[len(rid):]
                finding.reason=f"{target.doc_code}：{finding.reason}"

    def payee_details():
        ct,iv=c.pair()
        seller=c.get(ct,"seller")
        if norm(c.get(iv,"seller"))!=norm(seller):
            raise FactsUnavailable("合同、发票销售方尚未对应，不能串用收款信息")
        pays=c.all(PAY)
        if not pays:raise FactsUnavailable("缺少支付指令")
        unknown=[];matched=[]
        for pay in pays:
            try:
                if norm(c.get(pay,"payee"))!=norm(seller):
                    raise FactsUnavailable("收款人与本合同销售方未对应")
                matched.append(pay)
            except FactsUnavailable as exc:unknown.append(f"{pay.doc_code} 交易归属待核实：{exc}")
        pays=matched
        sources=[ct,*c.all(ORDER)]
        differences=[];bank_differences=[];observations=[];compared=0
        for source in sources:
            if source is not ct:
                try:
                    if identifier(c.get(source,"contract_no"))!=identifier(c.get(ct,"contract_no")) or norm(c.get(source,"seller"))!=norm(seller):
                        raise FactsUnavailable("订单与本合同或销售方未关联，不能串用收款信息")
                except FactsUnavailable as exc:
                    unknown.append(f"{source.doc_code}：{exc}");continue
            for key,label in (("payee_account","收款账号"),("payee_bank","收款行")):
                if source.fields.get(key) in (None,""):
                    try:c.checked_optional(source)
                    except FactsUnavailable as exc:unknown.append(f"{source.doc_code}.{key} 未核实：{exc}")
                    continue
                try:expected=c.get(source,key)
                except FactsUnavailable as exc:
                    unknown.append(str(exc));continue
                for pay in pays:
                    try:
                        actual=c.get(pay,key)
                        if key=="payee_bank" and any(not isinstance(value,str) or not value.strip() for value in (expected,actual)):
                            raise ValueError("收款行名称须为明确文本")
                        equal=account_number(expected)==account_number(actual) if key=="payee_account" else norm(expected)==norm(actual)
                    except ValueError as exc:
                        unknown.append(f"{source.doc_code} / {pay.doc_code} {label}：{exc}");continue
                    compared+=1
                    text=f"{source.doc_code} / {pay.doc_code} {label}：{expected} / {actual}"
                    observations.append(text)
                    if not equal:
                        (differences if key=="payee_account" else bank_differences).append(text)
        from .trade_terms import require_scope
        for source in sources:
            try:require_scope(c,source)
            except FactsUnavailable as exc:unknown.append(str(exc))
        reason="；".join([*observations,*unknown])
        if differences:
            c.add("T12","fail","已核实收款账号不一致；"+reason)
        elif unknown:
            c.add("T12","pending","收款信息仍缺核实事实；"+reason,"facts")
        elif bank_differences:
            c.add("T12","pending","收款行名称需核对语言、别名或实际差异；"+reason,"semantic")
        elif compared:
            c.add("T12","pass","已核对合同/订单所约定的收款信息相符；"+reason)
        else:
            c.add("T12","not_applicable","原件已核读，合同/订单未约定收款账号及收款行；不作本项比较")
    c.run("T12",payee_details)

    def payment_method():
        ct=c.one(CT)
        contract=identifier(c.get(ct,"contract_no"))
        if not contract:raise FactsUnavailable("合同号为空，需先核实交易归属")
        unknown=[];interpret=[];differences=[];observations=[]
        for source in [ct,*c.all(ORDER)]:
            try:
                if source is not ct and identifier(c.get(source,"contract_no"))!=contract:
                    raise FactsUnavailable("订单与当前合同未关联，不能套用其他交易的支付条款")
                from .trade_terms import require_scope
                if source.fields.get("payment_terms") in (None,""):
                    if source.sources.get("payment_terms"):
                        c.evidence.append(source.sources["payment_terms"])
                    if c.get(source,"payment_terms_absence_checked") is not True:
                        raise FactsUnavailable("支付条款未约定须单独核读并标记为布尔真；其他可选字段核读不能替代")
                    verification=source.sources["payment_terms_absence_checked"].verification
                    if verification!="reviewer" and not (c.snapshot.allow_gold and verification=="gold_manual"):
                        raise FactsUnavailable("支付条款未约定须审核人独立核读；OCR自报已核读不能代替")
                    observations.append(f"{source.doc_code}：核读确认未约定支付条款")
                    require_scope(c,source)
                    continue
                terms=c.get(source,"payment_terms")
                if not isinstance(terms,str) or not terms.strip():
                    raise FactsUnavailable(f"{source.doc_code} 支付条款须为已核对的完整文本")
                literal=norm(terms)
                observations.append(f"{source.doc_code} 支付条款：{terms}")
                if literal in OTHER_PAYMENT_METHODS:differences.append(source.doc_code)
                elif literal not in ALLOWED_PAYMENT_METHODS:interpret.append(source.doc_code)
                scope=require_scope(c,source)
                if literal in ALLOWED_PAYMENT_METHODS and norm(scope.clauses)!=literal:
                    interpret.append(source.doc_code)
            except FactsUnavailable as exc:unknown.append(f"{source.doc_code}：{exc}")
        reason="；".join([*observations,*unknown])
        if differences:
            c.add("T13","fail","已写明的支付方式不在原表转账/TT/现金范围内；"+reason)
        elif unknown:
            c.add("T13","pending","合同/订单支付条款事实未核实；"+reason,"facts")
        elif interpret:
            c.add("T13","pending","完整支付条款需研判是否约定支付方式及其条件，不能按关键词放行；"+reason,"semantic")
        elif any(source.fields.get("payment_terms") not in (None,"") for source in [ct,*c.all(ORDER)]):
            c.add("T13","pass","合同/订单写明的支付方式为转账/TT/现金；"+reason)
        else:
            c.add("T13","not_applicable","原件已核读，合同/订单未约定支付方式；"+reason)
    c.run("T13",payment_method)

    from .trade_dates import evaluate_dates
    evaluate_dates(c)

    # Completeness is part of the result. A partially supported checklist never silently passes.
    done={f.rule_id for f in c.results}
    for rid,name,group,cell,capability in CATALOG:
        if rid in done:continue
        c.evidence=[]
        if capability=="clarification":
            why=("原表日期方向需业务确认，保留原文，不自行反转" if rid=="A01" else
                 "原表买方行疑似重复卖方描述；字段梳理版已修正，需确认主体与运输方例外")
            route="facts"
        elif "external" in capability:
            why="需要带来源和有效期的外部核验结果，尚未核验"
            route="external"
        else:
            why=("核对文字金额与汇款金额的数值及币种是否一致；缺事实或表述实质有歧义须复核，"
                 "不新增原规则未要求的语言或版式条件" if rid=="B02" else
                 "需要条款语义、完整事实与适用条件，尚不能确定")
            route="semantic"
        c.add(rid,"pending",why,route)
    return c.results
