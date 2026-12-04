"""鉴权路由：登录发放 JWT。"""
import os

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Role, User
from ..schemas import Token
from ..security import create_access_token, get_current_user, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/demo-prefill")
def demo_prefill(payload: dict, request: Request, db: Session = Depends(get_db)):
    """Return only an explicitly configured demo identity after a same-origin role click."""
    if os.getenv("DEMO_LOGIN_PREFILL_ENABLED", "").lower() != "true":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="演示快捷登录未启用")
    allowed_origin = os.getenv("DEMO_LOGIN_PREFILL_ORIGIN", "")
    if not allowed_origin or request.headers.get("origin") != allowed_origin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="请从本站选择演示角色")
    role = payload.get("role") if isinstance(payload, dict) else None
    if role not in (Role.OPERATOR.value, Role.REVIEWER.value):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="角色无效")
    prefix = "DEMO_LOGIN_MAKER" if role == Role.OPERATOR.value else "DEMO_LOGIN_CHECKER"
    username, password = os.getenv(f"{prefix}_USERNAME", ""), os.getenv(f"{prefix}_PASSWORD", "")
    if not username or not password:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该演示角色尚未配置")
    user = db.query(User).filter(User.username == username).first()
    if not user or not user.is_active or user.role.value != role:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该演示角色尚未配置")
    return JSONResponse({"username": username, "password": password}, headers={"Cache-Control": "no-store"})


@router.post("/login", response_model=Token)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == form.username).first()
    if not user or not verify_password(form.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
        )
    token = create_access_token(subject=user.username, role=user.role.value)
    return Token(access_token=token, role=user.role.value, display_name=user.display_name, user_id=user.id)


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {"user_id": user.id, "username": user.username, "display_name": user.display_name, "role": user.role.value}
