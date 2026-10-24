"""Subprocess-only fault injection; never connects to the deployment database."""
import asyncio
from pathlib import Path
import sys
from unittest.mock import patch
import os

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))


def main():
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.database import get_db
    from app.main import app
    from app.security import create_access_token
    from app.business_review.graph import run_review, evaluate

    root=Path(sys.argv[1]).resolve()
    engine=create_engine(f"sqlite:///{(root/'business.sqlite').as_posix()}",connect_args={"check_same_thread":False})
    sessions=sessionmaker(bind=engine)
    def override():
        with sessions() as db:yield db
    app.dependency_overrides[get_db]=override
    class CrashDecision:
        async def judge(self,*args):
            # No cleanup, exception handler or graph shutdown can run.
            os._exit(73)
    def count_rules(snapshot):
        with (root/"strong-calls.txt").open("a",encoding="utf-8") as stream:stream.write("strong\n")
        return evaluate(snapshot)
    async def execute(snapshot,**kwargs):
        return await run_review(snapshot,decision=CrashDecision(),**kwargs)
    with patch("app.config.UPLOAD_DIR",root/"uploads"),patch("app.parsing.jobs.DATA_DIR",root/"runs"), \
         patch("app.business_review.graph.evaluate",side_effect=count_rules), \
         patch("app.routers.business_review.run_review",side_effect=execute):
        # Do not enter lifespan: the production database is never initialized.
        client=TestClient(app)
        response=client.post("/api/tasks/REVIEW-TEST/business-review/run",headers={
            "Authorization":"Bearer "+create_access_token("review","reviewer")})
        raise RuntimeError(f"Crash hook was not reached: {response.status_code}")


if __name__=="__main__":main()
