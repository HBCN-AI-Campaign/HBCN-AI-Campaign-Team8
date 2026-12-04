"""FastAPI 应用入口。

启动：
    cd backend
    uvicorn app.main:app --reload
文档：http://127.0.0.1:8000/docs
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .config import UPLOAD_DIR as _UPLOAD_DIR
from .database import Base, engine, verify_business_schema
from .routers import review_models, rule_sets
from .routers import assistant, assistant_rag, auth, customers, files, glossary, materials, parsing, rule_management, tasks, workbench_mail, supporting_export


@asynccontextmanager
async def lifespan(app: FastAPI):
    verify_business_schema(engine)
    yield


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)

# 允许前端 mockup（file:// 或本地静态服务器）跨域调用
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(review_models.router)
app.include_router(rule_sets.router)
app.include_router(auth.router)
app.include_router(customers.router)
app.include_router(tasks.router)
app.include_router(parsing.router)
app.include_router(files.router)
app.include_router(materials.router)
app.include_router(assistant.router)
app.include_router(assistant_rag.router)
from .routers import light_source_reuse
app.include_router(light_source_reuse.router)
app.include_router(glossary.router)
app.include_router(rule_management.router)
app.include_router(workbench_mail.router)
app.include_router(supporting_export.router)

# 上传原件由 files 路由鉴权读取，不静态托管。
_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/api/health")
def health():
    return {"status": "ok", "app": settings.APP_NAME}


@app.get("/api/meta")
def meta():
    """当前部署的版本标识，供前端显示与回追。"""
    from .version import meta as version_meta
    from .parsing.field_policy import policy_summary
    return {**version_meta(), "field_policy": policy_summary()}
