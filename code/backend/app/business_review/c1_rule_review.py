"""Bounded all-rule C1 review; schema/ID checks only on result application."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from queue import SimpleQueue, Empty as QueueEmpty

from .c1 import C1Client, VERSION, Question, ReviewInputMismatch, decide, review_batch_key, review_batches
from .verifications import effective_rule_projection, field_decisions
from .risk_baseline import rule_risk_baseline
from ..parsing.current import current_parsing
from ..parsing.source_context import field_source_context
from ..config import settings


def _review_field_decisions(decisions):
    """Carry current human provenance and separately labelled machine history."""
    names = ('value', 'working_value', 'suggested_value', 'verification_status',
             'issues', 'scope', 'value_origin', 'reason', 'reminder',
             'selected_candidate_id', 'source', 'human_verification', 'machine_history')
    return {key: {name: deepcopy(value.get(name)) for name in names}
            for key, value in decisions.items()}


# These findings split two workbook rows out of the historical goods finding.
# Keep the historical mapping untouched while making the source relationship
# explicit for the new, independently reviewed IDs.
_SOURCE_ALIASES = {
    "SUPPORTING__PURPOSE_COVERAGE": {
        "source_group_id": "SUPPORTING__GOODS_OR_SERVICE", "source_rows": {57},
    },
    "SUPPORTING__GOODS_FOL_PURPOSE": {
        "source_group_id": "SUPPORTING__GOODS_OR_SERVICE", "source_rows": {60},
    },
}


# Interpret the existing source rule; these notes supply no case facts or result.
_RULE_INTERPRETATION_NOTES = {
    'R06S02': '依本轮正式表述条件，比较申请实际填写的完整授信描述及改变含义的限定，不以仅产品相同或另条币种/金额检查代替本项。文字匹配不证明本申请适用该主体/授信；仅有对应疑点时保留具体前提，描述上限不当本次提款额，不跨币种裸比或由描述差异推定超额。',
    'R08S02': '区分参考数值比较与本条对应授信可用金额：分配表的比较须注明所列授信品种、主体及静态范围，不得仅据表内比较认定本笔已符合对应授信可用金额要求。公开汇率仅作注明日期和价型的参考；如合同要求银行确定的汇率而尚未取得，结论及子项也须保留此折算条件，不能只放引文。确需人工时，只核本项仍缺的具体依据；已有充分可用余额依据时不重复索历史已用明细。',
    'R12S03': '用途判断结合本笔已关联交易及拟付款的具体事实；申请中的概括用途不能替代具体资金用途。先自主读取已提供的相关材料，再判断是否命中本条禁限；未读取不能声称材料未提供或将这一步转交人工。实际用途仍不明时，只指出缺少的具体交易事实；仅拟用款不等于已经支付或挪用。',
    'R11S05': '先按本笔主体及授信品种阅读FOL适用条款，判断是否约定特别还款计划（日期、金额或比例）；必要时自主读取续页及工具后续分页。字段空不代表原件没有计划，也不要求证明计划绝对不存在。适用条款未约定此类计划时，说明范围及依据，按本条条件判断不适用，不因缺累计提款台账另造必补要求。确有适用计划时才结合其要求及累计提款核对，缺金额、比例或累计数据就保留具体缺口；适用品种或计划本身仍有实质歧义时说明待核点。普通贷款期限、提前还款权不自动等同特别还款计划，不把期限相符冒充计划匹配。',
    'R03S01': '按当前规则比较提款指令引用的授信函日期与FOL最初或最新日期，不将签发日、续期日、接受截止、签署日期混作同一日期。两处引用日期相等只证明本项日期匹配，不能据此认定授信函已经有效接受。若获准原文同时存在接受截止早于签发/续期等内部日期矛盾，在本项reminder中明确标注为FOL关联日期风险，保留原文页码、接受条件及另行约定例外；不要擅改年份、宣告全函无效或把该疑点变成商业合同规则失败。缺实际接受、回送或另约证据只说明该关联风险尚未核实，不改变本题已有依据的日期匹配结论，也不阻断独立项目。',
    'R10S03': '先按适用品种的完整利率条款判断本项例外，不能以某个中文关键词未命中或概括字段缺词推断原件未约定。英文to be agreed by the Lender and the Borrower等同义表述，若明确在提用/续借日前由贷借双方议定并载于申请/通知，应按本条来源规则识别例外；最终数字未知不等于该例外不成立。区分本项例外成立、申请中利率选项/公式可读及实际议定是否有证据，不能用例外声称全部利率条件已核实。利率可以是基准加减点等公式，不必强求固定百分数；不从利差、未勾选选项或缺失基准值推算最终数字。原代码关键词原判仅作审计，不覆盖当前条款语义；本题不受无关有效性疑点牵连。',
    'R31S01': '先按当前规则的文档范围识别实际生效/接受条件，逐文件区分签发日、接受截止、签署/回送和实际接受证据；不能把签发等同接受。若授权证据中的授信函或其他相关文件也有日期冲突，明确作为该文件的关联风险，不冒充商业合同本身违约或擅自扩张当前规则范围。保留unless otherwise agreed等完整例外；日期先后矛盾应指出原文和页码，不擅改年份，不据此宣告全套材料无效。缺实际接受、签署回送或另行约定证据时列missing_evidence和条件结论；有例外不证明例外已行使，缺证据也不等于已证实未接受/已失效。能独立核对的其他文件继续。',
    'R25S04': '先识别当前合同/发票/订单是否已有明确账期、起算事件及日期，再按该真实条款计算到期日并比较提款日；仅无明确期限时才使用现行规则的备用期间条件。日期字段空不能替代原文日期；按证据区分提款日、申请日及付款日。明确超过约定账期不能仅泛称需语义审核，也不能被同案无关缺口掩盖；条款修改或展期未提供就不编造，具体缺口按missing_evidence保留。将材料内部可独立算出的期限冲突，与该合同/提单已确定适用于当前支付及提款分开：若transaction_scope仍有影响本题的未决关联，清楚指出“若适用本笔则超期”的风险、日期和待证前提，不将条件风险写成全笔已确定违反；关联未定但已有独立证据足以确认适用或其他违反时仍可独立结论，逐题说明依据，不把一切uncertain当作不能判断。',
    'R07S02': '先区分额度计价币种与可提用币种：额度表或USD等值上限不等于只允许该币种提款。结合本笔拟使用授信、主体及FOL对应品种的Utilization正文、utilization_currency和facility_terms核对，保留provided that等条件；RMB/CNY名称差异应按实际币种语义解释。跨品种条款不能直接套用；对应品种或条件有真实缺口时明确列出，不据单个allowed_currencies字段确定不通过，也不因别处出现允许币种就泛化通过。适用品种对应关系若仍影响本题结论，应给needs_review并说明，不能一边pass一边仅在提醒里要求确认该对应关系。本题只判断币种范围，其他不影响币种适用的额度/主体要求归其对应规则。',
    'R17S01': '按本条“币种相等时支付指令加总金额应大于等于提款金额”的实际条件判断，保留所有已提供的支付指令。其他规则中的授信名称、额度或日期疑点不能抹掉本题已有证据成立的同币种金额违反；只有本题适用性或计算输入有实际缺口时列明该缺口，不凭假设补出未提供的支付指令。',
    'R14S02': '顶层disbursement_threshold为空不证明FOL未约定。结合tranches、disbursement_method、facility_terms及相应正文查明门槛所属品种、借款人和计量对象；先列明条款的计算对象：单笔payment、提款总额或累计余额。若原件约束单笔payment，必须使用对应支付金额，不能用提款总额替代后认定已触发；原规则表达式与原件对象不一致应说明该差异，不能静默改套。若在所有有证据支持的可能条件下，已选择的支付方式均满足要求，可据此独立判断而不强制先确认借款人分组；若不同适用条件会改变本题结论，才列出具体未决点。不擅选某组门槛，也不用not_applicable掩盖已存在的条件条款。',
    'R27S01': '国家比较须解释不同语言、名称顺序或简称所指的实际国家；纯字符串不同不等于国别不符。名称有真实歧义时结合已提供的银行/运单/报关上下文说明疑点，不能凭常识补写原件或自动等同不同国家。',
    'R30S01': '逐商品核对币种、计量单位、单价单位及已有价格口径差异，依据原件完成单位换算。高精度单价换算后按另一原件实际显示位数舍入相符，且同商品折算数量、列示总额一致、无相反价格口径证据时，可判断本项按原件显示精度一致，不额外要求客户提供舍入政策。明确这是显示精度的一致性，不能声称隐藏的完整精度已严格相等或原件明载某种舍入政策；不自设金额/百分比容差。不能由显示精度解释的差异、真实币种/税基/商品冲突及缺少必要换算依据仍须保留。列示总额与按已舍入单价反算的金额分开，反算残差不自动等于少付款；单价一致也不覆盖其他规则的真实金额风险。计算放在reason中，evidence_refs引用实际输入原文，不能把计算值伪装成原文引句；reason、risk_reason和subrule_results保持一致。',
    'R30S02': '已有合同可与发票比较时，不因缺订单重索订单。仅依据已提供页说明是否见单价浮动或变更；未提供的续页不推定内容，也不抹掉可见价差，确需核实只指出相关改价依据。',
    'R33S01': '原条件要求合同或订单明确约定支付方式；先依据原件区分结算渠道与账期/付款期限，不把账期字段机械当成触发事实。示例不是封闭允许名单；若原件只给账期，说明可确认的内容及支付方式缺口，不能判支付方式不合规，也不能推定方式已合规。同案支付指令中的实际渠道证据可以辅助说明，但不能冒充合同已有约定；若原件事实已证明当前规则触发条件不成立，可据该条件判not_applicable；若仅当前摘录不足以确认触发，才说明具体证据缺口，不强制补一个业务定义未要求必填的渠道。付款期限疑点属于对应日期规则，不能为本题补造条款或无故推定逾期。',
}


def _has_unversioned_reads(row):
    """External/unknown tool results have no stable version to reuse against."""
    trace = row.get('trace') or []
    if not isinstance(trace, list):
        return True
    return any(not isinstance(item, dict) or
               (item.get('runtime_event') == 'external_source_receipts' and
                (item.get('lookups') or item.get('sources'))) or
               (item.get('runtime_event') == 'tool' and
                (item.get('name') not in {'read_authorized_evidence', 'submit_business_review_result'}
                 or item.get('status') not in {'running', 'completed'}))
               for item in trace)


def _scoped_reuse_receipt(row, finding, task_version):
    """Keep only server-owned evidence reads that unchanged local docs can prove stable."""
    if row.get('service_error') or not isinstance(finding.get('reuse_basis'), dict):
        return None
    trace = row.get('trace') or []
    if not isinstance(trace, list):
        return None
    finals = [item for item in trace if isinstance(item, dict) and
              item.get('route') == 'opencode-sdk' and 'evidence_reads' in item]
    if not finals or any(not isinstance(item, dict) for item in trace):
        return None
    # Admission/wait receipts describe capacity only; they read no evidence.
    if any(item.get('runtime_event') not in
           (None, 'tool', 'external_source_receipts', 'admission', 'capacity_wait')
           or (item.get('runtime_event') == 'tool' and
               (item.get('name') not in {'read_authorized_evidence', 'submit_business_review_result'}
                or item.get('status') not in {'running', 'completed'}))
           or (item.get('runtime_event') == 'external_source_receipts' and
               (item.get('lookups') or item.get('sources')))
           for item in trace):
        return None
    allowed = set(finding['reuse_basis'].get('document_codes') or [])
    models = []
    for final in finals:
        if final.get('evidence_scope') != 'batch_visible_plus_authorized_task':
            return None
        model_hash = final.get('model_input_sha256')
        if not isinstance(model_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', model_hash):
            return None
        reads = final.get('evidence_reads')
        queries = final.get('evidence_query_receipts')
        if not isinstance(reads, list) or not isinstance(queries, list) or len(reads) != len(queries):
            return None
        for read, query in zip(reads, queries):
            if not isinstance(read, dict) or not isinstance(query, dict) or read.get('delivery') != 'query':
                return None  # Offset reads and unknown tools observe the whole task.
            params = query.get('input')
            if (not isinstance(params, dict) or params.get('doc_code') not in allowed
                    or 'source_ref' in params or not isinstance(params.get('query', ''), str)
                    or not isinstance(query.get('match_count'), int)
                    or query.get('match_count') != read.get('match_count')
                    or query.get('source_refs') != read.get('source_refs')
                    or not isinstance(query.get('result_sha256'), str)
                    or not re.fullmatch(r'[0-9a-f]{64}', query['result_sha256'])):
                return None
        models.append({'model_input_sha256': model_hash, 'evidence_queries': queries})
    return {'policy': 1, 'basis_hash': finding['reuse_basis']['hash'],
            'source_task_version': task_version, 'models': models}


def _can_reuse_c1(prior, finding, task_version):
    if _has_unversioned_reads(prior.get('c1_review') or {}):
        return False
    current = finding.get('reuse_basis')
    if not isinstance(current, dict):
        return True  # Direct C1 callers predate incremental basis; service always supplies one.
    if (prior.get('initial_review_basis') or {}).get('task_version') == task_version:
        return True
    receipt = prior.get('c1_reuse_receipt')
    if not isinstance(receipt, dict) or receipt.get('policy') != 1:
        return False
    if receipt.get('basis_hash') != current.get('hash') or not receipt.get('models'):
        return False
    return all(isinstance(model, dict) and isinstance(model.get('model_input_sha256'), str)
               and re.fullmatch(r'[0-9a-f]{64}', model['model_input_sha256'])
               for model in receipt['models'])


@lru_cache(maxsize=1)
def _checklist_rules():
    source = Path(__file__).resolve().parents[4] / "database" / "material" / "checklist_rules.json"
    return {rule["id"]: rule for rule in json.loads(source.read_text(encoding="utf-8"))["rules"]}


@lru_cache(maxsize=1)
def _finding_source_rows():
    source = Path(__file__).resolve().parents[4] / "docs" / "integration" / "第八套规则到网站finding映射-20261026.json"
    return json.loads(source.read_text(encoding="utf-8"))["mapping"]


def _mapping_reference(row):
    keys = ("source_workbook", "source_sheet", "source_row", "source_cells", "business_group_id",
            "subrule_id", "source_seq", "must_do", "source_note", "source_logic",
            "website_finding_id", "mapping_note")
    return {key: row[key] for key in keys if key in row}


def _source_rule(rid):
    numbered = re.fullmatch(r"R(\d{2})S(\d{2})", rid)
    if numbered:
        rule_no, sub_no = map(int, numbered.groups())
        # V2 regroups the same 86 source details: amount-in-words joins 17,
        # contract/order numbers split into 20~22, and buyers join sellers in 26.
        source_group = {
            18: "DRAWDOWN_VS_PAYMENT__ACCOUNT", 19: "FACILITY_LETTER_VS_PAYMENT__REMITTER",
            20: "SUPPORTING__CONTRACT_NO", 21: "SUPPORTING__CONTRACT_NO",
            22: "SUPPORTING__CONTRACT_NO", 23: "SUPPORTING__BILL_OF_LADING_NO",
            24: "SUPPORTING__GOODS_OR_SERVICE", 25: "SUPPORTING__DATE_AND_TERM",
            26: "SUPPORTING__SELLER",
        }
        group_id = source_group.get(rule_no) or list(_checklist_rules())[rule_no - 1]
        source_seq = sub_no
        if rid == "R17S03":
            group_id, source_seq = "PAYMENT__AMOUNT_IN_WORDS", 1
        elif rule_no == 21:
            source_seq = 2
        elif rule_no == 22:
            source_seq = sub_no + 2
        elif rule_no == 26 and sub_no >= 5:
            group_id, source_seq = "SUPPORTING__BUYER", sub_no - 4
        elif rid == "R30S03":
            source_seq = 4
        definition = _checklist_rules()[group_id]
        subrule = next(sub for sub in definition["sub_rules"] if sub["seq"] == source_seq)
        rows = [row for row in _finding_source_rows()
                if row.get("subrule_id") == f"{definition['id']}__{source_seq}"]
        return {"status": "mapped", "website_finding_id": rid,
                "business_group_id": definition["id"],
                "mapping_kind": "numbered_workbook_detail", "rule_no": rule_no, "sub_no": sub_no,
                "source_file": "database/material/checklist_rules.json",
                "mapping_rows": [_mapping_reference(row) for row in rows],
                "source_definition": {**definition, "sub_rules": [subrule]}}
    mapping_rows = [row for row in _finding_source_rows() if row.get("website_finding_id") == rid]
    alias = _SOURCE_ALIASES.get(rid)
    if alias:
        source_id = alias["source_group_id"]
        rows = [row for row in _finding_source_rows()
                if row.get("business_group_id") == source_id
                and row.get("source_row") in alias["source_rows"]]
        definition = _checklist_rules().get(source_id)
        if definition and rows:
            subrule_ids = {row["subrule_id"] for row in rows}
            filtered = {**definition, "id": rid,
                        "source_business_group_id": source_id,
                        "source_alias": rid,
                        "sub_rules": [sub for sub in definition.get("sub_rules", [])
                                      if f"{source_id}__{sub['seq']}" in subrule_ids]}
            aliased_rows = [{**_mapping_reference(row), "alias_finding_id": rid}
                            for row in rows]
            return {"status": "mapped", "website_finding_id": rid,
                    "business_group_id": rid, "source_business_group_id": source_id,
                    "mapping_kind": "explicit_business_finding_alias",
                    "mapping_source": "docs/integration/第八套规则到网站finding映射-20261026.json",
                    "mapping_rows": aliased_rows,
                    "source_file": "database/material/checklist_rules.json",
                    "source_definition": filtered}
    groups = {row["business_group_id"] for row in mapping_rows}
    if len(groups) == 1:
        source_id = next(iter(groups))
        definition = _checklist_rules().get(source_id)
        if definition:
            subrule_ids = {row["subrule_id"] for row in mapping_rows}
            filtered = {**definition, "sub_rules": [sub for sub in definition.get("sub_rules", [])
                        if f"{source_id}__{sub['seq']}" in subrule_ids]}
            return {"status": "mapped", "website_finding_id": rid, "business_group_id": source_id,
                    "mapping_kind": "mapping_artifact_website_finding_id",
                    "mapping_source": "docs/integration/第八套规则到网站finding映射-20261026.json",
                    "mapping_rows": [_mapping_reference(row) for row in mapping_rows],
                    "source_file": "database/material/checklist_rules.json",
                    "source_definition": filtered}
    definition = _checklist_rules().get(rid)
    if definition:
        return {"status": "mapped", "website_finding_id": rid, "business_group_id": rid,
                "mapping_kind": "exact_rule_id_without_historical_website_row",
                "mapping_source": "database/material/checklist_rules.json",
                "source_file": "database/material/checklist_rules.json",
                "mapping_rows": [_mapping_reference(row) for row in _finding_source_rows()
                                 if row.get("business_group_id") == rid],
                "source_definition": definition}
    routed_elsewhere = [row for row in _finding_source_rows() if row.get("business_group_id") == rid]
    reason = (f"Checklist source group is mapped by the baseline artifact to {sorted(groups)}; "
              "this website finding has no direct source subrule mapping. Keep its current finding conditions for C1, without reassigning source rows.") if routed_elsewhere else (
              "该 finding 是专项服务、解析/适用性 gate 或新增规则，原 checklist_rules.json 无同义来源组；保留现有 finding 条件供 C1 初判，不推造 checklist 条件。")
    return {"status": "unmapped", "website_finding_id": rid, "business_group_id": None,
            "mapping_kind": "no_direct_checklist_group",
            "mapping_source": "docs/integration/第八套规则到网站finding映射-20261026.json",
            "source_file": "database/material/checklist_rules.json",
            "mapping_rows": [], "reason": reason}


def review_rules(task, findings, client, *, previous_findings=None, rule_snapshot=None):
    client = client or C1Client()
    from .c1_workflow import node_type
    from .rule_settings import bind_rule_settings
    from ..rule_management.sdk_adapter import finding_metadata
    bindings = bind_rule_settings(task, findings, rule_snapshot)
    selected = {f['finding_id']: f for f in findings if
        f.get('tier') != 'parse_quality' and node_type(f['rule_id']) == 'business_c1'}
    if len(selected) != sum(f.get('tier') != 'parse_quality' and
                           node_type(f['rule_id']) == 'business_c1' for f in findings):
        raise ValueError('Duplicate finding instance identity')
    if not selected:
        return None
    questions, rules, disabled = [], [], {}
    dependency_receipts = {}
    previous = {f['finding_id']: f for f in (previous_findings or [])}
    reused_disabled = set()
    for rid, finding in selected.items():
        binding = bindings.get(rid)
        if binding and binding['skip_ai']:
            prior = previous.get(rid) or {}
            prior_row = prior.get('c1_review') or {}
            if (prior.get('rule_settings_enabled') is False
                    and prior.get('status') == 'needs_review'
                    and prior_row.get('status') == 'needs_review'
                    and prior_row.get('stage') == 'skipped'
                    and prior_row.get('route') == 'rule_settings_disabled'
                    and prior_row.get('execution_status') == 'not_run'):
                disabled[rid] = deepcopy(prior_row)
                reused_disabled.add(rid)
            else:
                disabled[rid] = deepcopy(finding['c1_review'])
            continue
        if binding and binding.get('data_dependencies'):
            from .rule_data_dependencies import DependencyUnavailable, load_rule_data_dependency
            loaded, receipts = [], []
            for dependency in binding['data_dependencies']:
                try:
                    source = load_rule_data_dependency(dependency, task, rule=binding)
                    receipts.append({key: source[key] for key in
                        ('document_id', 'content_sha256', 'title', 'status', 'passages')})
                    receipts[-1].update(library=source.get('library', dependency.get('library', 'shared')),
                                        owner_id=source.get('owner_id', dependency.get('owner_id')))
                    loaded.append({**dependency, 'library': receipts[-1]['library'],
                                   'owner_id': receipts[-1]['owner_id'],
                                   'title': source['title'], 'passages': source['passages']})
                except Exception as exc:
                    # Do not substitute whole-library search or stale review output.
                    known = isinstance(exc, DependencyUnavailable)
                    reason = str(exc) if known else '绑定资料读取失败，请稍后重试'
                    receipts.append({'document_id': str(dependency.get('document_id') or ''),
                        'library': dependency.get('library', 'shared'), 'owner_id': dependency.get('owner_id'),
                        'content_sha256': dependency.get('content_sha256'), 'title': exc.title if known else None,
                        'status': exc.status if known else 'unavailable', 'reason': reason, 'passages': []})
            dependency_receipts[rid] = receipts
            finding['data_dependency_receipts'] = deepcopy(receipts)
            if any(receipt['status'] != 'loaded' for receipt in receipts):
                no_match = all(receipt['status'] in {'loaded', 'no_match'} for receipt in receipts)
                reason = ('本规则绑定的资料本次未检索到可用依据；未命中不等于名单排除或符合规则，本项尚未完成判断。'
                          if no_match else '本规则绑定的资料当前不可用；缺少该依据，未据此作确定性结论。')
                row = {'status': 'needs_review', 'value': None, 'stage': 'skipped',
                    'route': 'rule_data_dependency_no_match' if no_match else 'rule_data_dependency_unavailable',
                    'execution_status': 'not_run',
                    'model': None, 'confidence': None, 'evidence_refs': [], 'trace': [],
                    'reason': reason, 'reminder': [reason],
                    'data_dependency_receipts': deepcopy(receipts)}
                if no_match:
                    row.update(review_issue='missing_evidence', completion_cause='required_evidence_missing')
                else:
                    row['service_error'] = 'rule_data_dependency_unavailable'
                disabled[rid] = row
                finding.update(status='needs_review', why=reason, reason=reason,
                    requires_resolution=True, completion_cause=row.get('completion_cause'),
                    route=row['route'], c1_review={**row, 'final_approval': False})
                continue
            binding['_resolved_data_dependencies'] = loaded
        baseline = rule_risk_baseline(finding['rule_id'])
        source_mapping = ((binding or {}).get('rule_revision') or {}).get('source_mapping') or _source_rule(finding['rule_id'])
        source_definition = source_mapping.get("source_definition")
        original_definition, transfers = None, []
        if rid == "SUPPORTING__GOODS_OR_SERVICE" and source_definition:
            for alias_id in _SOURCE_ALIASES:
                if alias_id in selected:
                    alias_definition = _source_rule(alias_id).get("source_definition") or {}
                    transfers.extend({"seq": sub["seq"], "finding_id": alias_id}
                                     for sub in alias_definition.get("sub_rules", []))
            if transfers:
                original_definition = source_definition
                source_definition = {**source_definition, "sub_rules": [
                    sub for sub in source_definition["sub_rules"]
                    if sub["seq"] not in {transfer["seq"] for transfer in transfers}]}
        proposition = None
        numbered_context = {
            "R06S02": "DRAWDOWN_VS_FACILITY_LETTER__FACILITY",
            "R12S02": "DRAWDOWN_VS_FACILITY_LETTER__PURPOSE",
            "R24S01": "SUPPORTING__GOODS_OR_SERVICE",
            "R24S05": "SUPPORTING__PURPOSE_COVERAGE",
            "R24S08": "SUPPORTING__GOODS_FOL_PURPOSE",
        }
        if finding['rule_id'] in numbered_context:
            from .c1_workflow import RULE_PROPOSITIONS
            proposition = RULE_PROPOSITIONS[numbered_context[finding['rule_id']]][1]
        if rid in {"SUPPORTING__PURPOSE_COVERAGE", "SUPPORTING__GOODS_FOL_PURPOSE"}:
            from .c1_workflow import RULE_PROPOSITIONS
            proposition = RULE_PROPOSITIONS[rid][1]
        question_definition = (("本轮执行业务规则定义：" if transfers else "原始业务规则完整定义：") +
            json.dumps(source_definition, ensure_ascii=False, sort_keys=True)
            if source_definition else "当前 finding 无直接 checklist 来源定义；按以下现有 finding 条件独立初判：" +
            json.dumps({key: finding.get(key) for key in ('rule_name', 'why', 'suggestion')}, ensure_ascii=False))
        if proposition:
            question_definition += "\n现行分题条件：" + proposition
        if binding:
            # The editable task is current; old source text is audit history.
            original_definition = deepcopy(source_definition)
            source_definition = {'id': finding['rule_id'],
                'docs': (source_definition or {}).get('docs') or [], 'sub_rules': [{
                    'seq': finding.get('sub_no') or binding['rule_revision']['sub_no'],
                    'docs': (source_definition or {}).get('docs') or [],
                    'logic': binding['ai_prompt'], 'note': binding['description']}]}
            question_definition = ('本轮固定规则修订（以下为现行AI检查条件）：' + json.dumps({
                'rule_id': finding['rule_id'], 'version': binding['rule_version'],
                'description': binding['description'], 'ai_prompt': binding['ai_prompt'],
                'dependencies': binding['dependencies']}, ensure_ascii=False) +
                '。source_definition_original、source_mapping及代码原判只供来源/计算审计，'
                '不得把历史提示当成另一套现行检查条件。')
            if binding.get('_resolved_data_dependencies'):
                question_definition += (
                    '\n本规则绑定了本次经办人有权使用的指定库区、编号及版本资料。以下资料仅用于本规则；'
                    '不得改用其他库区、他人私库或其他版本，也不得把知识库资料当作客户原件事实。'
                    '按资料用途、适用范围分析。若本规则配置的资料用途需要查名单或比对具体对象，'
                    '从本轮实际读到的授权原件及当前字段自主识别与该用途有关的对象，以其原文名称、编号等事实生成query；'
                    '即使对象出现在明细叙述中，也须调用rag_search(action=search, library=绑定库区, document_id=绑定编号)定向检索，'
                    '必要时用同文件read继续读原文，核对返回content_sha256与绑定版本一致。'
                    '自动预载片段只是候选，不代替上述对象查询；只按本规则配置用途核查，不扩大为全案人员或国别筛查。'
                    '名称匹配仅是线索，不等于同一主体；还须按实际身份信息及本案适用时点判断，当前快照不证明历史有效。'
                    '引用时在 evidence_refs 使用片段的 external_source_ref、'
                    '原有页码（无页码时填 null）和逐字 text，不填客户材料 doc_code；'
                    '若资料为制裁名单或其他完整目录，返回的检索片段不是完整名单；未命中或片段未出现某主体，不等于已确认其不在名单。'
                    '只有完整且可核验的名单范围足以支持时，才作确定排除结论；否则保留具体未决点并说明实际覆盖范围。资料回执：' +
                    json.dumps(binding['_resolved_data_dependencies'], ensure_ascii=False))
            baseline = {**(baseline or {}), 'level': binding['importance']}
        if note := _RULE_INTERPRETATION_NOTES.get(finding['rule_id']):
            question_definition += ('\n原规则语义参考（仅在与本轮当前生效的检查条件一致时使用；'
                '不得覆盖rule_snapshot中用户已编辑生效的描述、条件或适用范围）：' + note)
        if finding.get('transaction_scope'):
            if finding['transaction_scope'].get('association_source') == 'maker':
                question_definition += ('\n仅审核transaction_scope所指支付指令的交易材料组。'
                    '材料比较范围由经办人指定，以该人工关联为准，不重新推断或替换归属。'
                    '人工关联不证明内容一致；仍核对本组主体、金额、编号、条款及真实缺口。'
                    '其他组材料即使经授权可查询，也只作参考，不能作为本组实质比较对象或不一致依据。'
                    '全案合计归全案规则，不在本组重新分摊。')
            else:
                question_definition += ('\n仅审核transaction_scope所指支付指令的交易材料组。'
                    '关系为AI工作推断，不是原件已核实；检查其理由、候选及未匹配引用。'
                    '关联不确定且影响本题时needs_review、review_issue=missing_evidence；'
                    '不以全案第一合同/订单为各组基准，不把其他组引用当作本组不一致，'
                    '也不能只选同号文件掩盖已有关联材料的错号。全案合计归全案规则，不在本组重新分摊。')
        if baseline:
            question_definition += (
                "\n规则预设风险（实质违反时的通常影响，不是本案结论）：" +
                json.dumps(baseline, ensure_ascii=False) +
                "。结合本案真实问题、涉及金额、资金去向和合规后果独立给出最终risk_level及risk_reason；"
                "预设中/低风险出现重大纰漏可升为高风险。无实质问题不因规则预设高而认定本案高风险；"
                "证据不足据实说明，不强制评级，不从pass/fail、置信度或技术错误换算风险。")
        if finding['rule_id'] in {'DRAWDOWN__COMMITMENT_TEXT', 'R15S01'}:
            question_definition += (
                "\n承诺内容是固定字段表既定字段，规范键为commitment；旧来源表达式commitment_text指同一业务内容。"
                "字段空值或RULE_FIELD_NOT_INSTANTIATED不是原件无承诺的证据。"
                "直接结合提款原文source_context及已有字段证据自主查找第2条确认/承诺和后续跨页正文；"
                "不要要求人先填写承诺或先选择关联才能分析。提款source_context是本案原文，不因此成为标准文本。"
                "按本轮现行规则，优先复用已提供且有采用依据的适用标准，按已知条件核对正文及续页；未获采用的测试模板仅作候选。"
                "缺标准时如实needs_review并说明版本或适用依据缺口，仍可报告有来源的候选文本比较；"
                "不把标准缺口说成原件缺承诺；已有候选全文时先核采用/适用依据，确需人工只指向该缺口，不笼统重索全文。"
                "未取得采用依据不等于银行已否决候选，检索失败不等于标准不存在；基准未核实本身不证明客户实质违规。"
                "文本一致不证明承诺已实际履行；"
                "不能编造标准或在适用未明时认定符合正式标准，不新增每案人工批准，其他独立项继续。")
        if transfers:
            question_definition += ("\n本轮执行归属：" + json.dumps(transfers, ensure_ascii=False) +
                "；这些子规则由对应独立finding执行，本项仅执行上述剩余定义。"
                "source_definition_original和source_mapping_rows仅保留原始来源审计，不重复执行移交项；"
                "其余禁止领域、监管法规、行内手册和审批等来源要求仍保留，不因拆分而删除。")
        supplement = finding.get('supplemental_info') or (rule_snapshot or {}).get('supplemental_info', {}).get(rid)
        if supplement:
            question_definition += ("\n用户为本项补充的信息（待核实，不是原件事实，不是必须采纳的结论）：" + str(supplement)
                + "；结合获授权原件核查，仅用于本项，不据此跳过规则。")
        if finding['rule_id'] in {'DRAWDOWN__COMMITMENT_TEXT', 'R15S01'} and settings.DEMO_COMMITMENT_BASELINE_ENABLED:
            source = Path(__file__).resolve().parents[4] / 'database' / 'material' / 'demo_commitment_templates.json'
            try:
                demo_baseline = json.loads(source.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                question_definition += '\n已启用Demo承诺基准，但配置正文读取失败；如实说明该来源缺口，其他独立项继续。'
            else:
                question_definition += (
                    '\n本Demo用户已明确采用以下两份确切测试版模板作为承诺文本比较基准，'
                    '不再逐案索采用批准、认证或重复全文；此采用只限Demo，不表示银行正式版本已核定。'
                    '按本申请语言及原文条件比较承诺正文和续页；模板中的空白申请值不是应填答案，'
                    '不将不同语言模板的措辞差异当作客户修改。保留真实适用条件，文本比较不证明实际履行。'
                    '上文针对尚无采用依据候选的要求不适用于这两份已采用的Demo基准。'
                    '以下为独立模板来源，不是客户原件，不伪作本案原件引文：'
                    + json.dumps(demo_baseline, ensure_ascii=False))
        questions.append(Question(rid, question_definition + f"\n规则《{finding.get('rule_name', rid)}》：独立判断本项业务要求是否满足。"
            "原规则结果是计算输入而非终点；识别输入、单位、主体或条款错误可解释后改判。"
            "输出pass/fail/needs_review/not_applicable；提醒另列，缺BBox和候选冲突不自动等于无法判断。"
            "输出risk_level（high/medium/low或null）、risk_reason（简短理由或null）及related_fields（[{doc_id,field_key}]）。"
            "风险依据真实条款、事实、缺口和影响评价，不由结论状态、置信度、必做属性或执行状态推导；只列输入中可确认的关联字段。"
            "不得编造原件、金额或外部核验结果。"))
        rules.append({**{k: finding.get(k) for k in ('rule_id', 'rule_name', 'status', 'raw_status',
            'rule_no', 'sub_no', 'why', 'suggestion', 'evidence', 'automation_blocked', 'completion_cause')},
            "rule_id": rid, "business_rule_id": finding['rule_id'],
            "risk_baseline": baseline,
            **({'transaction_scope': deepcopy(finding['transaction_scope']),
                'document_ids': finding['document_ids']} if finding.get('transaction_scope') else {}),
            "source_mapping": {k: v for k, v in source_mapping.items() if k not in {"source_definition", "mapping_rows"}},
            "source_mapping_rows": source_mapping.get("mapping_rows", []),
            "source_definition": source_definition,
            **({'rule_settings': {key: binding[key] for key in ('rule_version', 'rule_content_hash',
                'description', 'ai_prompt', 'importance', 'dependencies', 'data_dependencies')},
                'data_dependency_sources': deepcopy(binding.get('_resolved_data_dependencies') or []),
                'source_definition_original': original_definition} if binding else {}),
            **({"source_definition_original": original_definition,
                "source_execution_transfers": transfers} if transfers else {})})
        if finding.get('subject_scope'):
            subject = finding['subject_scope']
            rules[-1]['subject_scope'] = deepcopy(subject)
            rules[-1]['transaction_scope'] = {'scope_id':subject.get('id'), 'document_ids':finding.get('document_ids', []),
                'subject':deepcopy(subject), 'kind':'guarantee_subject'}
            rules[-1]['document_ids'] = finding.get('document_ids', [])
        assignment = (finding.get('reuse_basis') or {}).get('batch_dependencies') or {}
        if assignment.get('group_id'):
            rules[-1]['_review_group_id'] = assignment['group_id']
    documents = []
    for doc in sorted(task.documents, key=lambda item: item.doc_code):
        parsing = current_parsing(doc.fields or {})
        decisions = field_decisions(doc)
        working_fields = {k: v for k, v in (doc.fields or {}).items() if not k.startswith('_')}
        for key, decision in decisions.items():
            working_fields[key] = decision['working_value']
        documents.append({'doc_code': doc.doc_code, 'doc_id': getattr(doc, 'id', None),
            'pdf_file': getattr(doc, 'pdf_file', None), 'source_sha256': parsing.get('source_sha256'),
            'type_code': getattr(doc.type_code, 'value', doc.type_code),
            'classification': deepcopy(parsing.get('classification')),
            'field_source_context': field_source_context(getattr(doc.type_code, 'value', doc.type_code)),
            'fields': working_fields,
            'field_decisions': _review_field_decisions(decisions),
            'sources': doc.field_sources or {},
            # Keep rule projection and parser classification separate: neither
            # is authority to overwrite the other's value/status/absence kind.
            '_rule_fields': effective_rule_projection(doc),
            'machine_fields': {k: {
                **deepcopy(a.get('machine') or {}),
                'evidence': deepcopy((a.get('machine') or {}).get('evidence',
                                     (a.get('machine') or {}).get('evidence_refs') or [])),
                'candidates': deepcopy((a.get('machine') or {}).get('candidates') or [])}
                for k, a in (parsing.get('fields') or {}).items()},
            'facility_context': parsing.get('facility_context'), 'document_errors': parsing.get('document_errors')})
        from .c1_evidence import authorized_source_context
        documents[-1]['source_context'] = authorized_source_context(doc)
        documents[-1]['page_count'] = documents[-1]['source_context'].get('page_count')
    from .service import case_customer_identity, input_fingerprint
    base = {'task_id': getattr(task, 'id', None), 'task_version': input_fingerprint(task),
            'review_knowledge': deepcopy(getattr(task, 'review_knowledge', None)),
            'case_customer_identity': case_customer_identity(task),
            'case_customer_context': 'case_customer_identity是经办人建单填写的本次客户号与中英文名称，独立于OCR及FOL原件。'
                '本次主体以case_customer_identity建单中英文为准；仅历史显式建单borrower带source=operator_case_input时按兼容值使用。'
                '提款函未载客户姓名本身不要求补姓名；旧facility_context里仅因此产生的DRAWDOWN_BORROWER_UNRESOLVED不作为本次补件依据。'
                '若原件确有与建单客户不一致姓名，保留真实矛盾；汇款人、买方等独立主体检查不变。'
                '不得用FOL识别值反填建单输入后自己与自己比对，也不能把经办人填写当作原件引文。未填写的历史case不虚构该输入。',
            'document_index': [{'doc_code': doc['doc_code'], 'doc_id': doc['doc_id'],
                                'type_code': doc['type_code']} for doc in documents],
            'shared_facility_context': [{'doc_code': doc['doc_code'], 'context': doc['facility_context']}
                                        for doc in documents if doc.get('facility_context')],
            'fol_special_terms_scope': '本版FOL特殊条款专项比对仅包括本次提款适用的循环贷款、透支贷款相关内容。'
                '结合提款及完整授信上下文判断品种和条款适用性，不按章节关键词截断。'
                '其他品种特殊条款保留原文来源，不混入本项；此范围不删除或豁免授信、主体、额度、币种、用途、利率、期限及合规等常规检查。'
                '各规则仍按当前生效定义执行，不用专项范围覆盖用户已编辑生效的检查条件。'
                '授信主体或品种的对应关系若仍影响本条判断，在主结论中保留具体适用前提；原件本身可独立成立的比较继续，不把关联未明写成已适用或当然不适用。',
            'field_metadata_context': '字段必填性、缺失分类、原因和问题是分析上下文，不是批准闸门。'
                '_rule_fields与machine_fields可能冲突，须保留并结合真实证据自主分析；'
                'field_decisions中value_origin=human的working_value是当前人工值；'
                'human_verification是仍绑定当前值及来源的人工核实，reason仅为其实际依据，空值表示未记说明。'
                'machine_history以及该字段的machine_fields、旧候选和模型转述只代表此前机器读法，'
                '旧reason/issues已被替代为历史说明，不得当作当前人工值的说明或同级当前冲突，'
                '也不得仅据旧候选与当前值不同重复制造字段冲突。'
                '人工核实字段不等于业务规则通过；若当前原件中另有独立、可定位的真实矛盾，'
                '应指出该原文证据与当前值的具体差异，保留适用条件和未决业务要求；'
                '当前来源缺失、document_errors或实际原文读取失败仍须如实保留，不因人工改值而忽略。'
                '不得把unknown自动改为原件不存在，也不得因缺失标签自动判通过。'}
    from .review_configuration import read_config, is_guarantee
    config=read_config(task)
    base.update({key:config[key] for key in ('rule_set_id','privacy_enabled')})
    if (rule_snapshot or {}).get('system_context') is not None:
        base['system_context'] = deepcopy(rule_snapshot['system_context'])
        base['system_context_source'] = ('审核请求接受时冻结的系统上下文；review_business_date为Asia/Shanghai业务日期，'
            '并非OCR材料字段或人工确认事实。同名材料字段不得覆盖该日期，执行和重试不得改用当前时钟。'
            '上下文缺值时据实说明，不向用户索要原件中的审核日期。')
    from ..rule_management.catalog import digest
    base['review_definition_hash'] = digest(config.get('definition', {}))
    if is_guarantee(task):
        base.pop('fol_special_terms_scope', None)
        base['case_customer_context']='客户输入与原件角色分开。按当前规则集及subject_scope分别核对担保主体，不把不同保证人的材料、身份或签署互相补值。'
    if client is not None:
        client.authorized_documents = documents
    outputs, all_rows = [], dict(disabled)
    for rid in selected:
        if rid in disabled:
            continue
        finding = previous.get(rid) or {}
        row = finding.get('c1_review') or {}
        if (not (bindings.get(rid) or {}).get('data_dependencies')
                and finding.get('c1', {}).get('version') == VERSION and not row.get('service_error')
                and row.get('model') == client.review_model
                and _can_reuse_c1(finding, selected[rid], base['task_version'])
                and (row.get('status') in {'pass', 'fail', 'not_applicable', 'needs_review'} or finding.get('resolution'))):
            all_rows[rid] = deepcopy(row)
    reused_rows = set(all_rows)
    reused_ids = [rid for rid in all_rows if rid not in disabled or rid in reused_disabled]
    pending = [(q, rule) for q, rule in zip(questions, rules) if q.id not in all_rows]
    planned = list(review_batches(base, pending))
    review_started = time.perf_counter()
    from ..execution.progress import report_progress
    # Thread starts enter this queue only; the parent writes progress snapshots.
    started_groups = SimpleQueue()
    group_details = {}
    for index, (batch, payload) in enumerate(planned):
        types = set().union(*(set(review_batch_key(rule)) for _, rule in batch))
        scoped = (payload.get('transaction_scope') or {}).get('document_ids')
        related = [doc for doc in task.documents
                   if (not types or getattr(doc.type_code, 'value', doc.type_code) in types)
                   and (scoped is None or getattr(doc, 'id', None) in scoped)] if types else []
        names = list(dict.fromkeys(rule.get('rule_name') or '业务规则核对' for _, rule in batch))
        label = '、'.join(names[:2]) + (f'等 {len(batch)} 项核对' if len(batch) > 2 else '')
        group_details[index] = {'id': str(index), 'label': label,
            'materials': [Path(str(getattr(doc, 'pdf_file', None) or doc.doc_code).replace('\\', '/')).name
                          for doc in related]}
    if planned:
        report_progress('review_groups', '正在执行材料交叉核对', total=len(planned), completed=0, active=[])

    def execute_group(index, batch, payload):
        # Only detached DTOs enter a worker; all finding/ORM mutation stays below.
        payload = deepcopy(payload)
        batch_questions = [q for q, _ in batch]
        associated_types = set().union(*(set(review_batch_key(rule)) for _, rule in batch))
        scoped_ids = (payload.get('transaction_scope') or {}).get('document_ids')
        payload['documents'] = [doc for doc in documents
                                if (not associated_types or doc['type_code'] in associated_types)
                                and (scoped_ids is None or doc['doc_id'] in scoped_ids)]
        # No declared dependency means a directory-only first prompt, not a
        # second full-case inline copy. The authorized evidence tool still
        # receives every document through C1Client.authorized_documents.
        payload['visible_document_codes'] = ([doc['doc_code'] for doc in payload['documents']]
                                             if associated_types else [])
        authorized_documents = documents
        if (payload.get('transaction_scope') or {}).get('kind') == 'guarantee_subject':
            authorized_documents = [doc for doc in documents if doc['doc_id'] in (scoped_ids or [])]
            payload['document_index'] = [{key: doc[key] for key in ('doc_code', 'doc_id', 'type_code')}
                                         for doc in authorized_documents]
        group_client = C1Client(authorized_documents=deepcopy(authorized_documents), review_model=client.review_model, allow_escalation=client.allow_escalation)
        state = json.dumps(payload, ensure_ascii=False, default=str)
        started = time.perf_counter()
        started_groups.put(index)
        try:
            output = decide(state, batch_questions, group_client)
        except ReviewInputMismatch:
            output = {'items': {q.id: {'status': 'needs_review', 'stage': 'sdk',
                'reason': '本组AI回执与本轮输入不匹配，未应用', 'trace': [],
                'service_error': 'c1_input_mismatch'} for q in batch_questions}}
        except Exception as exc:
            output = {'items': {q.id: {'value': None, 'status': 'needs_review', 'stage': 'sdk',
                'reason': 'C1批次失败：' + type(exc).__name__, 'trace': [], 'route': 'deepseek',
                'service_error': 'c1_batch_failed'} for q in batch_questions}}
        output['request_chars'] = len(state)
        output['sdk_request_chars'] = output.get('sdk_request_chars', len(state))
        output['group_execution'] = {'index': index,
            'finding_ids': [q.id for q in batch_questions],
            'started_offset_seconds': round(started - review_started, 6),
            'finished_offset_seconds': round(time.perf_counter() - review_started, 6),
            'seconds': round(time.perf_counter() - started, 6)}
        return output, group_client.calls

    max_workers = settings.BUSINESS_REVIEW_GROUP_CONCURRENCY
    completed = {}
    if planned:
        active, last_completed = set(), None
        with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix='c1-review') as pool:
            futures = {pool.submit(execute_group, index, batch, payload): index
                       for index, (batch, payload) in enumerate(planned)}
            remaining = set(futures)
            while remaining:
                done, remaining = wait(remaining, timeout=.25, return_when=FIRST_COMPLETED)
                changed = bool(done)
                while True:
                    try:
                        active.add(started_groups.get_nowait())
                        changed = True
                    except QueueEmpty:
                        break
                # Collect groups that finished during start-event draining too,
                # so a worker's replacement is not listed beside finished work.
                newly_done = {future for future in remaining if future.done()}
                done |= newly_done
                remaining -= newly_done
                changed = changed or bool(newly_done)
                for future in done:
                    index = futures[future]
                    completed[index] = future.result()
                    active.discard(index)
                if done:
                    latest = max(completed, key=lambda i: completed[i][0]['group_execution']['finished_offset_seconds'])
                    last_completed = group_details[latest]
                if changed:
                    report_progress('review_groups', '正在执行材料交叉核对', total=len(planned),
                        completed=len(completed), active=[group_details[i] for i in sorted(active)],
                        last_completed=last_completed)
    for index in range(len(planned)):
        output, calls = completed[index]
        outputs.append(output)
        if client is not None:
            client.calls.extend(calls)
        all_rows.update(output['items'])
    current_version = input_fingerprint(task)
    for rule in rules:
        rid = rule['rule_id']
        finding = selected[rid]
        row = all_rows.get(rid) or {'status': 'needs_review', 'reason': 'C1缺少该ID结果',
                                   'service_error': 'c1_missing_item'}
        if current_version != base['task_version']:
            row = {'status': 'needs_review', 'reason': '输入版本已变化，旧AI结果未应用',
                   'route': 'stale_input', 'trace': row.get('trace') or []}
        all_rows[rid] = row
        if rid in dependency_receipts:
            row['data_dependency_receipts'] = deepcopy(dependency_receipts[rid])
            finding['data_dependency_receipts'] = deepcopy(dependency_receipts[rid])
        status = row.get('status', 'needs_review')
        finding['rule_result_before_c1'] = {k: rule[k] for k in (
            'raw_status', 'status', 'why', 'automation_blocked', 'completion_cause')}
        finding['c1_review'] = {**row, 'final_approval': False}
        finding['hard_rule_difference'] = rule.get('raw_status') == 'fail' and status != 'fail'
        finding.update(status=status, confidence=row.get('confidence'), reason=row.get('reason'),
            risk_level=row.get('risk_level'), risk_reason=row.get('risk_reason'),
            summary_issue_key=row.get('summary_issue_key'),
            summary_issue_reason=row.get('summary_issue_reason'),
            related_fields=row.get('related_fields') or [],
            reminder=row.get('reminder') or [], evidence_refs=row.get('evidence_refs') or [],
            route=row.get('route'), model_trace=row.get('trace') or [],
            requires_resolution=status in {'fail', 'needs_review'} or finding['hard_rule_difference'],
            automation_blocked=False, completion_cause=row.get('completion_cause'))
        finding['why'] = row.get('reason') or 'C1未决'
        finding['initial_review_basis'] = {'kind': 'c1_initial_review', 'task_version': base['task_version'],
                                          'stage': row.get('stage'), 'final_approval': False}
        if rid in reused_rows:
            if previous.get(rid, {}).get('c1_reuse_receipt'):
                finding['c1_reuse_receipt'] = deepcopy(previous[rid]['c1_reuse_receipt'])
        elif current_version == base['task_version']:
            receipt = _scoped_reuse_receipt(row, finding, base['task_version'])
            if receipt:
                finding['c1_reuse_receipt'] = receipt
        finding['c1'] = {'items': {rid: row}, 'version': VERSION}
        finding['tier'] = 'c1_initial_review'
        if rid in bindings:
            metadata = finding_metadata(bindings[rid], row.get('related_fields') or [])
            # C1 already checked these references against the authorized task
            # documents; an editable dependency list is not an AI field allowlist.
            configured = metadata['related_fields']
            instance_docs = finding.get('document_ids')
            discovered = [ref for ref in row.get('related_fields') or []
                          if instance_docs is None or ref['doc_id'] in instance_docs]
            metadata['configured_related_fields'] = configured
            metadata['ai_related_fields'] = deepcopy(discovered)
            metadata['related_fields'] = configured + [ref for ref in discovered if ref not in configured]
            metadata['field_association_source'] = 'versioned_rule_dependencies_and_c1'
            finding.update(metadata)
    return {'items': all_rows, 'batches': outputs, 'reused_rule_ids': reused_ids,
            'execution': {'max_workers': max_workers, 'groups': len(planned),
                          'seconds': round(time.perf_counter() - review_started, 6)},
            'request_chars': sum(o['request_chars'] for o in outputs)}
