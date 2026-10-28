"""Initialize local reviewer accounts without creating business data.

Run from ``code/backend`` with ``python -m app.seed``. Real customers,
documents, tasks, and review results must enter through the authenticated
upload and parsing workflow; this script never manufactures them.
"""
from .database import Base, SessionLocal, engine
from .models import Role, User
from .security import hash_password


def seed() -> None:
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(User).first():
            print("· 用户已存在，跳过账号初始化")
            return
        db.add_all([
            User(username="operator", display_name="业务经办人·张三",
                 hashed_password=hash_password("operator123"), role=Role.OPERATOR),
            User(username="reviewer", display_name="审核人员·李四",
                 hashed_password=hash_password("reviewer123"), role=Role.REVIEWER),
        ])
        db.commit()
        print("✓ 已创建本地开发账号 operator / reviewer（密码见本地脚本）")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
