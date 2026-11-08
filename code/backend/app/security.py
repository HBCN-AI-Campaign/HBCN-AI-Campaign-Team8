"""鉴权与权限（RBAC 雏形）。

- 密码哈希：passlib bcrypt
- 令牌：JWT（python-jose）
- 依赖：get_current_user / require_role
"""
import datetime as dt

import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db
from .models import Role, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")


def hash_password(plain: str) -> str:
    # bcrypt 上限 72 字节，超出截断（与官方建议一致）
    pw = plain.encode("utf-8")[:72]
    return bcrypt.hashpw(pw, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    pw = plain.encode("utf-8")[:72]
    try:
        return bcrypt.checkpw(pw, hashed.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(subject: str, role: str) -> str:
    expire = dt.datetime.now(dt.timezone.utc) + dt.timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload = {"sub": subject, "role": role, "exp": expire}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    cred_exc = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="凭证无效或已过期",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM]
        )
        username: str | None = payload.get("sub")
        if username is None:
            raise cred_exc
    except JWTError:
        raise cred_exc

    user = db.query(User).filter(User.username == username).first()
    if user is None or not user.is_active:
        raise cred_exc
    return user


def require_role(*allowed: Role):
    """返回一个依赖，限定只有指定角色可访问。"""

    def _checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"需要角色 {[r.value for r in allowed]} 之一",
            )
        return user

    return _checker


# ============================================================
# 任务级授权（owner 写 + 被指派复核者终审模型）
# ============================================================
# 设计：系统里都是用户，是否能对某任务写取决于任务所有权，而非全局角色。
# - owner（创建者）拥有对该任务的全部写权限（改字段 / 判定事件 / 跑核对 / 补件 / 起草 A·B 草稿 / 提交终审）；
# - assigned reviewer（被指派复核者）对该任务只读，另加「终审决定」（退回 / 微调最终结论草稿并放行归档）；
# - 其他任意登录用户只读；
# - Role.REVIEWER 不再决定日常读写，仅用于标记「可被选为终审者」。
def is_task_owner(user: "User", task) -> bool:
    return task.submitted_by is not None and task.submitted_by == user.id


def is_task_reviewer(user: "User", task) -> bool:
    return task.assigned_reviewer_id is not None and task.assigned_reviewer_id == user.id


def can_write_task(user: "User", task) -> bool:
    """能否对该任务执行写动作（改字段 / 判定事件 / 跑核对 / 补件）。

    仅任务创建者（owner）可写。被指派复核者对任务**只读**，其唯一的写动作是
    终审决定（见 can_finalize_task），不包含改字段 / 跑核对等经办动作。
    """
    return is_task_owner(user, task)


def can_finalize_task(user: "User", task) -> bool:
    """能否对该任务执行终审决定：退回 / 归档（仅被指派复核者）。"""
    return is_task_reviewer(user, task)


def ensure_can_write(user: "User", task) -> None:
    if not can_write_task(user, task):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅任务创建者可修改该任务",
        )


def ensure_can_finalize(user: "User", task) -> None:
    if not can_finalize_task(user, task):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="仅被指派的复核者可执行终审决定（退回 / 归档）",
        )
