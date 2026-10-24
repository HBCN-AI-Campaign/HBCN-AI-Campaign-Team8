"""Read-only module storage inventory; run with every RAG writer stopped.

This does not stop writers, create a database backup, restore data, or authorize
publication. Use PostgreSQL's backup tools and deploy/BACKUP_RECOVERY.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid
from collections import Counter

from sqlalchemy import inspect, text

from .config import settings
from .database import sql_engine


FORMAT = "hbcn-rag-storage-inventory-v1"


class AuditError(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def original_inventory(data_dir, documents):
    """Check exact retained bytes, including pending and withdrawn originals."""
    root = Path(data_dir).resolve(strict=True)
    if not root.is_dir():
        raise AuditError("data_directory_missing")
    files, problems = [], Counter()
    for row in documents:
        try:
            document_id = str(uuid.UUID(row["id"]))
            if document_id != row["id"] or not re.fullmatch(r"[a-f0-9]{64}", row["sha256"]):
                raise ValueError
        except (ValueError, TypeError, KeyError):
            problems["invalid_document_identity"] += 1
            continue
        source = root / "originals" / document_id / "original"
        try:
            # The configured root may be a systemd StateDirectory symlink. No
            # symlink below that canonical root is an accepted original.
            if any(p.is_symlink() for p in [source, source.parent, source.parent.parent]):
                problems["unsafe_original"] += 1
                continue
            before = source.stat()
            if not stat.S_ISREG(before.st_mode):
                problems["unsafe_original"] += 1
                continue
            digest = hashlib.sha256()
            with source.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            after = source.stat()
        except FileNotFoundError:
            problems["missing_original"] += 1
            continue
        except OSError:
            problems["unreadable_original"] += 1
            continue
        fingerprint = lambda s: (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)
        if fingerprint(before) != fingerprint(after):
            problems["original_changed_during_audit"] += 1
        if after.st_size != row["size_bytes"]:
            problems["original_size_mismatch"] += 1
        if digest.hexdigest() != row["sha256"]:
            problems["original_sha256_mismatch"] += 1
        files.append({"document_id": document_id, "sha256": digest.hexdigest(),
                      "size_bytes": after.st_size, "state": row["state"]})
    return sorted(files, key=lambda item: item["document_id"]), dict(sorted(problems.items()))


def collect_inventory(engine, *, schema, data_dir):
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,48}", schema):
        raise AuditError("invalid_schema")
    quote = engine.dialect.identifier_preparer.quote
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            catalog = inspect(connection)
            names = sorted(catalog.get_table_names(schema=schema))
            if "documents" not in names or settings.RAG_VECTOR_TABLE not in names:
                raise AuditError("module_tables_missing")
            qualified = f"{quote(schema)}.{quote('documents')}"
            documents = list(connection.execute(text(
                f"SELECT id,sha256,size_bytes,state FROM {qualified} ORDER BY id"
            )).mappings())
            states = dict(sorted(Counter(row["state"] for row in documents).items()))
            files, problems = original_inventory(data_dir, documents)
            if states.get("queued", 0) or states.get("processing", 0):
                problems["unfinished_ingestion"] = states.get("queued", 0) + states.get("processing", 0)
            tables = {}
            for name in names:
                primary = catalog.get_pk_constraint(name, schema=schema)["constrained_columns"]
                if not primary:
                    raise AuditError("module_table_without_primary_key")
                table = f"{quote(schema)}.{quote(name)}"
                digest, count = hashlib.sha256(), 0
                order = ",".join("t." + quote(column) for column in primary)
                result = connection.execution_options(stream_results=True).execute(text(
                    f"SELECT to_jsonb(t) AS record FROM {table} AS t ORDER BY {order}"
                ))
                try:
                    for record in result:
                        encoded = canonical(record[0])
                        digest.update(len(encoded).to_bytes(8, "big"))
                        digest.update(encoded)
                        count += 1
                finally:
                    result.close()
                # PostgreSQL definitions, rather than SQLAlchemy type guesses,
                # retain vector dimensions, defaults, constraints and indexes.
                columns = connection.execute(text("""
                    SELECT a.attname,format_type(a.atttypid,a.atttypmod) AS type,
                           a.attnotnull,pg_get_expr(d.adbin,d.adrelid) AS default_value
                    FROM pg_attribute a
                    LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
                    WHERE a.attrelid=CAST(:table AS regclass) AND a.attnum>0 AND NOT a.attisdropped
                    ORDER BY a.attnum
                """), {"table": table}).mappings().all()
                constraints = connection.execute(text("""
                    SELECT conname,pg_get_constraintdef(oid) AS definition FROM pg_constraint
                    WHERE conrelid=CAST(:table AS regclass) ORDER BY conname
                """), {"table": table}).mappings().all()
                indexes = connection.execute(text("""
                    SELECT indexname,indexdef FROM pg_indexes
                    WHERE schemaname=:schema AND tablename=:name ORDER BY indexname
                """), {"schema": schema, "name": name}).mappings().all()
                definitions = {"columns": [dict(row) for row in columns],
                               "constraints": [dict(row) for row in constraints],
                               "indexes": [dict(row) for row in indexes]}
                tables[name] = {"rows": count, "rows_sha256": digest.hexdigest(),
                                "definition_sha256": hashlib.sha256(canonical(definitions)).hexdigest()}
    inventory = {"format": FORMAT, "schema": schema, "vector_table": settings.RAG_VECTOR_TABLE,
                 "tables": tables, "state_counts": states, "originals": files}
    return inventory, problems


def summary(inventory, problems, expected=None):
    matches = None if expected is None else canonical(inventory) == canonical(expected)
    return {"status": "passed" if not problems and matches is not False else "failed",
            "format": FORMAT, "document_count": sum(inventory["state_counts"].values()),
            "state_counts": inventory["state_counts"], "table_count": len(inventory["tables"]),
            "original_count": len(inventory["originals"]), "problems": problems,
            "expected_inventory_matches": matches,
            "inventory_sha256": hashlib.sha256(canonical(inventory)).hexdigest(),
            "scope": "observed_storage_integrity_only_not_writer_fencing_or_publication_approval"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write-inventory", type=Path, help="create a new restricted inventory; never overwrite")
    group.add_argument("--expected-inventory", type=Path, help="compare restored contents with an approved inventory")
    args = parser.parse_args(argv)
    # Reject wrong targets and output conflicts before opening a DB connection.
    if args.schema != settings.RAG_DATABASE_SCHEMA:
        parser.error("schema must match RAG_DATABASE_SCHEMA; configure the explicit target first")
    if not args.data_dir.is_dir():
        parser.error("data directory must already exist; this command never creates storage")
    if args.write_inventory and (not args.write_inventory.parent.is_dir() or args.write_inventory.exists()):
        parser.error("inventory parent must exist and output must be new")
    engine = None
    try:
        expected = json.loads(args.expected_inventory.read_text(encoding="utf-8")) if args.expected_inventory else None
        if expected is not None and (not isinstance(expected, dict) or expected.get("format") != FORMAT):
            raise AuditError("invalid_expected_inventory")
        engine = sql_engine()
        inventory, problems = collect_inventory(engine, schema=args.schema, data_dir=args.data_dir)
        report = summary(inventory, problems, expected)
        if report["status"] == "passed" and args.write_inventory:
            descriptor = os.open(args.write_inventory, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(canonical(inventory) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
        print(json.dumps(report, ensure_ascii=False))
        return 0 if report["status"] == "passed" else 2
    except Exception:
        # Driver errors can include DSNs, source names or SQL parameters.
        print(json.dumps({"status": "failed", "code": "storage_audit_unavailable"}))
        return 2
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
