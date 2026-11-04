"""Prepare/check/run a loopback RAG instance against an existing personal PG DB.

Never starts a process in prepare/check, initializes pgvector, copies business
data, or contacts OCR/models. Configuration contents and credentials stay local.
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import sys

from dotenv import dotenv_values, load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

RAG_ROOT = Path(__file__).resolve().parents[1]


def checked_target(value):
    url = make_url(value)
    if (url.host not in {"127.0.0.1", "localhost"}
        or not (url.database or "").startswith("hbcn_dev_") or url.database == "hbcn_dev_user"):
        raise ValueError("仅支持已获准成员的回环隧道专用开发库，不接受公共RDS或过渡共享库")
    return url


def write_env(path, values):
    # Parent must be the existing access-restricted user runtime directory.
    with path.open("x", encoding="utf-8") as file:
        for key, value in values.items():
            file.write(key + "=" + json.dumps(str(value), ensure_ascii=False) + "\n")


def prepare(args):
    backend = dotenv_values(args.backend_env)
    provider = dotenv_values(args.provider_env)
    url = checked_target(backend.get("DATABASE_URL") or "")
    folder = Path(args.output_dir).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    rag_file, backend_file = folder / "rag-personal.env", folder / "backend-personal.env"
    if rag_file.exists() or backend_file.exists():
        raise ValueError("个人配置已存在；保留其凭证和缓存，请直接check/run，不覆盖")
    token = secrets.token_urlsafe(36)
    provider_fields = ["BAILIAN_BASE_URL", "BAILIAN_API_KEY", "EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS",
                       "OCR_BASE_URL", "OCR_ENDPOINT_PATH", "OCR_TIMEOUT_SECONDS", "CHUNK_SIZE", "CHUNK_OVERLAP",
                       "ASSISTANT_RUNTIME_URL", "ASSISTANT_RUNTIME_TOKEN", "ASSISTANT_RUNTIME_RESOURCE_FILE",
                       "RAG_RUNTIME_MODE", "RAG_ANSWER_TIMEOUT_SECONDS", "RAG_TOTAL_TIMEOUT_SECONDS"]
    values = {key: provider[key] for key in provider_fields if provider.get(key)}
    values.update({"SERVICE_TOKEN": token, "RAG_ENGINE": "postgres", "RAG_PERSONAL_NAMESPACES_ENABLED": "true",
        "RAG_DATABASE_URL": url.difference_update_query(["options"]).render_as_string(hide_password=False),
        "RAG_DATABASE_RESOURCE_FILE": "", "RAG_SSH_RESOURCE_FILE": "",
        "RAG_POSTGRES_SSLMODE": url.query.get("sslmode", "disable"),
        "RAG_DATABASE_SCHEMA": "assistant_personal_20261031", "RAG_VECTOR_TABLE": "chunks_v1",
        "RAG_DATA_DIR": str(folder / "data"), "RAG_MAX_CONCURRENT_JOBS": "1", "RAG_SEARCH_MODE": "vector",
        "RAG_REFERENCES_ENABLED": "false", "PKULAW_MCP_ENABLED": "false", "RAG_WEB_CONTEXT_ENABLED": "false",
        "RAG_RERANK_PROVIDER": "disabled", "PERSONAL_RAG_PORT": str(args.port)})
    write_env(rag_file, values)
    write_env(backend_file, {"ASSISTANT_PERSONAL_RAG_BASE_URL": f"http://127.0.0.1:{args.port}",
                             "ASSISTANT_PERSONAL_RAG_TOKEN": token})
    print(json.dumps({"rag_config": str(rag_file), "backend_overlay": str(backend_file),
                      "database": url.database, "port": args.port, "started": False}))


def check(config):
    values = dotenv_values(config)
    if values.get("RAG_PERSONAL_NAMESPACES_ENABLED") != "true" or not values.get("SERVICE_TOKEN"):
        raise ValueError("必须使用显式个人隔离配置和独立服务凭证")
    url = checked_target(values.get("RAG_DATABASE_URL") or "")
    engine = create_engine(url.set(drivername="postgresql+psycopg"),
        connect_args={"connect_timeout": 4}, hide_parameters=True, pool_size=1, max_overflow=0)
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION READ ONLY"))
            row = connection.execute(text("SELECT current_database() AS database, "
                "(SELECT extversion FROM pg_extension WHERE extname='vector') AS pgvector")).mappings().one()
            if row["database"] != url.database:
                raise ValueError("实际数据库与获准配置不一致")
            if not row["pgvector"]:
                raise ValueError("该个人数据库尚未启用pgvector；由集成负责人仅在此个人库初始化扩展，不操作公共RDS")
            print(json.dumps({"database": row["database"], "pgvector": row["pgvector"],
                              "schema_partition": "ragp_<sha256(base-schema:personal-namespace)[:40]>",
                              "providers_called": False, "database_written": False}))
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prep = commands.add_parser("prepare")
    prep.add_argument("--backend-env", required=True)
    prep.add_argument("--provider-env", required=True)
    prep.add_argument("--output-dir", required=True)
    prep.add_argument("--port", type=int, default=18322)
    for name in ("check", "run"):
        commands.add_parser(name).add_argument("--config", required=True)
    args = parser.parse_args()
    try:
        if args.command == "prepare":
            prepare(args)
            return
        check(args.config)
        if args.command == "run":
            # Override inherited public-RAG settings with the dedicated config.
            load_dotenv(args.config, override=True)
            sys.path.insert(0, str(RAG_ROOT))
            import uvicorn
            uvicorn.run("app.main:app", host="127.0.0.1", port=int(os.environ.get("PERSONAL_RAG_PORT", "18322")))
    except ValueError as exc:
        parser.exit(2, str(exc) + "\n")
    except Exception as exc:
        # Connection exceptions can contain usernames/DSNs; print the type only.
        parser.exit(2, "个人知识库配置或连接检查失败：" + type(exc).__name__ + "\n")


if __name__ == "__main__":
    main()
