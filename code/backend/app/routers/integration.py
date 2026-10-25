"""对外集成接口（供对方同事的服务查询本平台数据）。

目前提供：按任务查询全部 t_doc_field（单据字段明细）。
内网同服务器调用 → 免鉴权（如需收敛，后续可加内部 API Key 校验）。
"""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db

router = APIRouter(prefix="/api/integration", tags=["integration"])


@router.get("/tasks/{task_code}/doc-fields")
def get_task_doc_fields(task_code: str, db: Session = Depends(get_db)):
    """按任务编号返回该任务全部单据字段（t_doc_field）明细。

    供对方智能审核服务按 task_code 拉取字段做研判（本平台调用对方时只传 task_code）。

    返回：
        {
          "task_code": "2026-0001",
          "documents": [
            {
              "doc_id": 1, "doc_code": "F1", "type_code": "FACILITY_LETTER",
              "pdf_file": "set_9/facility_letter.pdf",
              "fields": [
                {
                  "field_key": "borrower", "field_name": "借款人",
                  "field_value": "XX铜版纸制造有限公司",
                  "confidence": 0.97, "page_no": 1, "bbox": [..],
                  "is_edited": false, "source": "ocr"
                }, ...
              ]
            }, ...
          ]
        }
    """
    task = db.query(models.ReviewTask).filter_by(task_code=task_code).first()
    if not task:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="任务不存在")

    documents = []
    for d in task.documents:
        tcode = d.type_code.value if hasattr(d.type_code, "value") else str(d.type_code)
        fields = [
            {
                "field_key": df.field_key,
                "field_name": df.field_name,
                "field_value": df.field_value,
                "confidence": float(df.confidence) if df.confidence is not None else None,
                "page_no": df.page_no,
                "bbox": df.bbox,
                "is_edited": bool(df.is_edited),
                "source": df.source,
            }
            for df in d.doc_fields
        ]
        documents.append({
            "doc_id": d.id,
            "doc_code": d.doc_code,
            "type_code": tcode,
            "pdf_file": d.pdf_file,
            "fields": fields,
        })

    return {"task_code": task.task_code, "documents": documents}
