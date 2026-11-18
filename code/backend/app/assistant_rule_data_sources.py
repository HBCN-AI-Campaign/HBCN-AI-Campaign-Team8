"""Resolve rule data in the acting user's libraries without publishing originals."""
from types import SimpleNamespace
import re

import httpx

from .assistant_rag_catalog import trusted_shared_document
from .assistant_rag_scope import personal_request
from .rule_management.schemas import DataDependency
from .models import Role, User


def validated_rule_data_document(db, dependency, actor_id):
    item = dependency if isinstance(dependency, DataDependency) else DataDependency.model_validate(dependency)
    document_id = str(item.document_id)
    if item.library == "shared":
        if item.owner_id is not None:
            raise ValueError("公共资料不能绑定个人资料身份")
        try:
            document = trusted_shared_document(db, document_id, item.content_sha256)
        except (httpx.HTTPError, ValueError):
            raise ValueError("公共资料目录暂时无法读取，请稍后重试") from None
        if document is None:
            raise ValueError("绑定的公共资料尚未发布、已删除或版本已变化，请重新选择")
        return SimpleNamespace(document_id=document_id, content_sha256=document.content_sha256,
                               title=document.title, library="shared", owner_id=None)
    if type(actor_id) is not int or actor_id <= 0:
        raise ValueError("本次审核缺少经办人身份，无法读取个人资料")
    if item.owner_id is not None and item.owner_id != actor_id:
        raise ValueError("本规则依赖其他经办人的个人资料，本人无权读取，请补入或重新绑定有权使用的资料")
    actor = db.get(User, actor_id)
    if not actor or not actor.is_active or actor.role not in {Role.OPERATOR, Role.REVIEWER}:
        raise ValueError("本次经办人的个人资料权限当前不可用")
    try:
        payload = personal_request("GET", f"/api/v1/documents/{document_id}", user_id=actor_id).json()
    except (httpx.HTTPError, ValueError):
        raise ValueError("本人个人资料当前无法读取、已删除或不在本人的资料库中") from None
    document = payload.get("document", payload)
    sha = document.get("sha256")
    if (document.get("id") != document_id or document.get("state") != "ready"
            or document.get("retrievable") is not True
            or type(document.get("chunk_count")) is not int or document["chunk_count"] <= 0
            or not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{64}", sha)
            or (item.content_sha256 is not None and item.content_sha256 != sha)):
        raise ValueError("绑定的本人个人资料不可用、已删除或版本已变化，请重新选择")
    return SimpleNamespace(document_id=document_id, content_sha256=sha,
                           title=document.get("name") or document_id, library="personal", owner_id=actor_id)


def resolve_rule_data_dependency(db, dependency, actor_id):
    """Freeze identity and live version when saving; contains no credentials."""
    item = dependency if isinstance(dependency, DataDependency) else DataDependency.model_validate(dependency)
    document = validated_rule_data_document(db, item, actor_id)
    return {**item.model_dump(mode="json"), "content_sha256": document.content_sha256,
            "library": document.library, "owner_id": document.owner_id}
