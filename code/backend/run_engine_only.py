"""快速触发规则引擎审核（跳过 C1 大模型，避免长时间等待）。

用于演示截图：只跑规则引擎（含语义等价、币种折算），快速落库 check_results，
前端「智能审核」页面立即可见三段式结果。C1 大模型二次判断可在需要时单独触发。

用法：
    .venv/Scripts/python.exe -m run_engine_only 2026-0005 2026-0006
"""
from __future__ import annotations

import sys

from app.database import SessionLocal
from app import models
from app.business_review import orchestration


def run_engine(task_code: str) -> None:
    db = SessionLocal()
    try:
        task = db.query(models.ReviewTask).filter_by(task_code=task_code).first()
        if not task:
            print(f"[ERR] 任务 {task_code} 不存在")
            return
        reviewer = db.query(models.User).filter_by(username="reviewer").first()
        print(f"[RUN] 任务 {task_code}（id={task.id}）开始跑规则引擎（run_models=False，跳过 C1）...", flush=True)
        # run_models=False：只跑规则引擎 + 落库 check_results，不跑 C1 大模型
        persisted = orchestration.run_and_persist(db, task, actor_id=reviewer.id if reviewer else None,
                                                  run_models=False)
        task.needs_recheck = False
        db.commit()
        from collections import Counter
        c = Counter(r.status.value for r in persisted)
        print(f"[OK] 任务 {task_code} 规则引擎结果 {len(persisted)} 条：{dict(c)}", flush=True)
        # 打印语义相关规则结果
        for r in persisted:
            if r.rule_id in ("R17S02", "R06S02", "R05S02", "R12S02", "R12S03", "R24S01"):
                print(f"    [{r.status.value:4}] {r.rule_id} {r.rule_name}: {r.why[:80]}", flush=True)
    finally:
        db.close()


if __name__ == "__main__":
    codes = sys.argv[1:] or ["2026-0005", "2026-0006"]
    for code in codes:
        run_engine(code)
    print("\n全部完成。前端 http://127.0.0.1:5173 用 reviewer/reviewer123 登录查看。")
