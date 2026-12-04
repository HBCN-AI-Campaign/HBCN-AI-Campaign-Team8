"""Pure HTML report projection tests; no task service, database, OCR or AI calls."""
import re
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.business_review.report import render_business_review_report


def finding(rule_id, status="needs_review", risk_level=None, risk_reason=None, **extra):
    return {
        "finding_id": rule_id, "rule_id": rule_id, "rule_name": f"合成规则 {rule_id}",
        "tier": "c1_initial_review", "status": status, "risk_level": risk_level,
        "risk_reason": risk_reason, "why": "合成初判", "suggestion": "核对原文",
        "evidence": [["合成材料", "字段", "证据", {"file": "source.pdf", "page": 1,
                                              "bbox": [0.1, 0.2, 0.3, 0.4]}]],
        "requires_resolution": status in {"fail", "needs_review"}, **extra,
    }


def render(findings, *, is_current=True, events=(), advisories=None):
    task = SimpleNamespace(task_code="TEST-RISK", borrower="合成企业", documents=[],
                           drawdown_currency="USD", drawdown_amount=1, status="needs_review")
    run = SimpleNamespace(id=5, findings=findings, advisories=advisories or {},
                          decision_model={"status": "complete"}, input_hash="test-only-input",
                          created_at="2026-11-03T00:00:00Z")
    with patch("app.business_review.service.unresolved_findings", return_value=[]):
        with patch("app.business_review.cases.case_for_task", return_value=None):
            return render_business_review_report(task, run, events, is_current=is_current)


def section(html, rule_id):
    return next(row for row in re.findall(r"<section><h3>.*?</section>", html, re.S)
                if f" {rule_id} · " in row)


class ReportRiskProjectionTests(unittest.TestCase):
    def test_subject_names_distinguish_same_rule_in_export_and_are_html_escaped(self):
        html = render([finding('GUARANTEE', subject_label='<甲公司>&', finding_id='GUARANTEE__a'),
                       finding('GUARANTEE', subject_label='乙公司', finding_id='GUARANTEE__b'),
                       finding('LEGACY')])
        titles = re.findall(r'<h3>(.*?)</h3>', html)
        self.assertTrue(any('GUARANTEE · 合成规则 GUARANTEE · &lt;甲公司&gt;&amp;' in title for title in titles))
        self.assertTrue(any('GUARANTEE · 合成规则 GUARANTEE · 乙公司' in title for title in titles))
        self.assertNotIn('<甲公司>', html)
        self.assertTrue(any(title.endswith('LEGACY · 合成规则 LEGACY') for title in titles))

    def test_historical_run_marks_missing_rule_snapshot_as_not_recorded(self):
        html = render([finding('LEGACY')])
        self.assertIn('规则快照：</strong>not_recorded · —', html)
        self.assertIn('business-review-rule-snapshot-status" content="not_recorded', html)

    def test_process_report_leads_with_conclusions_and_folds_technical_and_long_details(self):
        item = finding('LONG', 'needs_review', 'medium', '仍需核实', why='完整判定说明 ' * 80)
        task = SimpleNamespace(task_code='TEST-RISK', borrower='合成企业', documents=[],
                               drawdown_currency='USD', drawdown_amount=1, status='to_recheck')
        run = SimpleNamespace(id=5, findings=[item], advisories={},
                              decision_model={'status': 'partial', 'threshold': 1,
                                  'rule_settings_snapshot': {'status': 'recorded',
                                      'snapshot_hash': 'a' * 64}},
                              input_hash='f' * 64, created_at='2026-11-03T00:00:00Z')
        with (
            patch('app.business_review.service.unresolved_findings', return_value=[item]),
            patch('app.business_review.cases.case_for_task', return_value=None),
        ):
            html = render_business_review_report(task, run, process_report=True)
        self.assertLess(html.index('结论先行：'), html.index('审核技术信息'))
        self.assertIn('<strong>任务状态：</strong>待复核', html)
        self.assertIn('<details class="tech-meta"><summary>审核技术信息</summary>', html)
        self.assertIn('审核输入指纹：</strong>' + 'f' * 64, html)
        self.assertIn('规则快照：</strong>recorded · ' + 'a' * 64, html)
        self.assertIn('name="business-review-rule-snapshot-hash" content="' + 'a' * 64, html)
        self.assertIn('name="business-review-binding-hash" content="', html)
        self.assertIn('第二层决策模型：</strong>partial（门槛 1）', html)
        self.assertIn("<details class='finding-detail'><summary>查看判定说明、建议与证据</summary>", html)
        self.assertIn('完整判定说明', html)
        self.assertIn('details:not([open]) > :not(summary){display:block!important}', html)
        self.assertNotIn('<details open', html)

    def test_instance_risks_are_independent_of_status_resolution_and_parsing(self):
        html = render([
            finding("PASS_HIGH", "pass", "high", "风险仍高"),
            finding("HUMAN_HIGH", "fail", "high", "风险未解除",
                    resolution={"action": "approve_exception", "actor_name": "复核员",
                                "recorded_at": "2026-11-03", "reason": "已留痕"}),
            finding("PENDING", "needs_review"),
            finding("MEDIUM", "pass", "medium", "中风险理由"),
            finding("LOW", "fail", "low", "低风险理由"),
            finding("REPEATED", "pass", "medium", finding_id="REPEATED-A"),
            finding("REPEATED", "pass", "low", finding_id="REPEATED-B"),
            finding("PARSING_READY", "needs_review", "high", "解析不是业务风险",
                    tier="parse_quality"),
        ])
        self.assertIn("业务规则 7 项", html)
        for level, label, count in (("high", "高风险", 2), ("medium", "中风险", 2),
                                    ("low", "低风险", 2), ("unrated", "未评定", 1)):
            self.assertIn(f'class="risk risk-{level}">{label} {count}</span>', html)
        self.assertIn('初判：通过</span> <span class="risk risk-high">高风险</span>',
                      section(html, "PASS_HIGH"))
        self.assertIn('class="risk risk-high">高风险</span>', section(html, "HUMAN_HIGH"))
        self.assertIn("人工处置：", section(html, "HUMAN_HIGH"))
        self.assertIn('class="risk risk-unrated">未评定</span>', section(html, "PENDING"))
        self.assertIn("解析诊断（不计业务风险）", section(html, "PARSING_READY"))
        self.assertNotIn('class="risk risk-high">', section(html, "PARSING_READY"))
        self.assertIn(".status{color:#475467}", html)
        for color in ("#cf2f24", "#b45309", "#1c7a43"):
            self.assertIn(color, html)

    def test_service_error_and_invalid_grade_are_unrated_and_reason_is_escaped(self):
        html = render([
            finding("FAILED_AI", "needs_review", "high", "过期的高风险理由",
                    c1_review={"service_error": "sdk_timeout"}),
            finding("INVALID", "fail", "critical", "非法等级理由"),
            finding("VALID", "pass", "high", "<img src=x onerror=alert(1)> & 已核实"),
        ])
        self.assertIn('class="risk risk-high">高风险 1</span>', html)
        self.assertIn('class="risk risk-unrated">未评定 2</span>', html)
        for rule_id in ("FAILED_AI", "INVALID"):
            self.assertIn('class="risk risk-unrated">未评定</span>', section(html, rule_id))
        self.assertNotIn("过期的高风险理由", html)
        self.assertNotIn("非法等级理由", html)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt; &amp; 已核实", section(html, "VALID"))
        self.assertNotIn("<img src=x onerror=alert(1)>", html)

    def test_historical_version_evidence_audit_and_print_content_are_preserved(self):
        item = finding("HISTORY", "pass", "medium", "风险原文")
        item.update(rule_revision={"version": 2, "content_hash": "a" * 64},
                    related_fields=[{"doc_id": 9, "field_key": "amount"}],
                    previous_resolution={"action": "补件", "reason": "旧处置"})
        html = render([item], is_current=False,
                      events=[{"created_at": "2026-11-03", "actor_name": "<复核员>",
                               "action": "resolve", "finding_id": "HISTORY", "reason": "<script>"}],
                      advisories={"HISTORY": {"answer": "摘要", "full_answer": "<完整说明>",
                                               "citations": [{"label": "合成出处"}]}})
        for text in ("基于历史版本", "历史版本原件快照未保存在本审核记录中", "本次规则版本：",
                     "v2 · aaaaaaaaaaaa", "本次字段关联：", "amount", "source.pdf", "坐标框",
                     "历史处置", "旧处置", "&lt;复核员&gt;", "&lt;script&gt;", "&lt;完整说明&gt;"):
            self.assertIn(text, html)
        self.assertIn("details:not([open]) > :not(summary){display:block!important}", html)


if __name__ == "__main__":
    unittest.main()
