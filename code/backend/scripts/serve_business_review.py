"""Local business acceptance with a pinned OCR tunnel alive for the server lifetime.

Credentials are read from untracked team configuration, never command arguments.
No replay data or OCR cache is injected. Stop the server to close the tunnel.
"""
import argparse
import os
from pathlib import Path
import sys


def configure_database(mode: str, data_dir: Path) -> None:
    """Choose the acceptance database explicitly; never replace configured PG."""
    configured = os.environ.get('DATABASE_URL', '').strip()
    if mode == 'postgres':
        from sqlalchemy.engine import make_url
        try:
            valid = bool(configured) and make_url(configured).get_backend_name() == 'postgresql'
        except Exception:
            valid = False
        if not valid:
            raise ValueError('PostgreSQL acceptance requires DATABASE_URL in the process environment; no SQLite fallback')
        return
    if configured:
        raise ValueError('Explicit SQLite acceptance requires DATABASE_URL to be unset; configured databases are not replaced')
    os.environ['DATABASE_URL'] = 'sqlite:///' + (data_dir / 'acceptance.db').as_posix()
    os.environ['BUSINESS_EXECUTION_MODE'] = 'isolated_test'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--team-root', type=Path, required=True)
    parser.add_argument('--data-dir', type=Path, required=True)
    parser.add_argument('--port', type=int, default=8004)
    parser.add_argument('--database-mode', choices=['postgres', 'sqlite'], default='postgres',
                        help='PostgreSQL requires DATABASE_URL; isolated SQLite is an explicit opt-in')
    args = parser.parse_args()
    configure_database(args.database_mode, args.data_dir)
    backend = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(backend))
    from preflight_parser_config import _read_env_file
    from parser_tunnel import OcrTunnel, SshModelClient
    cloud = _read_env_file(args.team_root / 'code/rag-service/.env')
    model = _read_env_file(args.team_root / 'code/backend/.env')
    for key, value in model.items():
        # MATERIALS_ROOT 不带 BUSINESS_REVIEW_ 前缀，但页面"载入真实材料套"必须靠它；
        # 不通传时 /api/materials/sets 恒为 configured:false，页面连入口都不渲染。
        if key.startswith('BUSINESS_REVIEW_') or key == 'BUSINESS_MATERIALS_ROOT':
            os.environ.setdefault(key, value)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    os.environ['BUSINESS_REVIEW_CASES_FILE'] = str(args.data_dir / 'cases.json')
    os.environ['DEBUG'] = 'false'
    for key in ('JWT_SECRET', 'ASSISTANT_RUNTIME_URL', 'ASSISTANT_RUNTIME_TOKEN'):
        if model.get(key): os.environ.setdefault(key, model[key])
    # Backend policy selects TextIn first and Paddle as its provider fallback.
    # The semantic adapter routes text to DeepSeek and images to Qwen.
    from app.parsing.config import APPROVED_SEMANTIC_MODEL, APPROVED_VISION_MODEL
    os.environ['PARSER_OCR_PROVIDER'] = 'textin'
    os.environ['PARSER_TEXTIN_UPLOAD_AUTHORIZED'] = 'true'
    # Image verification is what decides checkbox state, handwritten values and
    # every table/terms collection; with it off those fields can never be adopted.
    os.environ['PARSER_VISION_IMAGE_ENABLED'] = 'true'
    # Regional retries and pixel correction also need the image channel. They stay
    # off for now so a failure is attributable to the channel itself.
    os.environ['PARSER_REGIONAL_RETRY_PAGES'] = '0'
    os.environ['PARSER_VISUAL_CORRECTION_FIELDS'] = '0'
    os.environ['PARSER_SEMANTIC_MODEL'] = APPROVED_SEMANTIC_MODEL
    os.environ['PARSER_VISION_MODEL'] = APPROVED_VISION_MODEL
    os.environ['PARSER_VISION_BASE_URL'] = model.get('AI_BASE_URL', '')
    os.environ['PARSER_VISION_API_KEY'] = model.get('AI_API_KEY', '')
    with OcrTunnel(cloud['RAG_SSH_RESOURCE_FILE'], cloud['RAG_SSH_HOST_KEY_SHA256']) as tunnel:
        os.environ['PARSER_OCR_BASE_URL'] = tunnel.url
        os.environ['OCR_BASE_URL'] = tunnel.url
        from app.parsing.config import get_settings
        from app.parsing.pipeline import ParsingPipeline
        from app.parsing.providers import HSBCSemanticProvider
        from app.parsing import jobs
        cfg = get_settings()
        def pipeline(progress=None):
            return ParsingPipeline(cfg, semantic=HSBCSemanticProvider(cfg, client=SshModelClient(tunnel)), progress=progress)
        jobs.ParsingPipeline = pipeline
        from app.main import app
        import uvicorn
        print('BUSINESS_REVIEW_LIVE_OCR_TUNNEL_READY', flush=True)
        uvicorn.run(app, host='127.0.0.1', port=args.port, access_log=False)


if __name__ == '__main__':
    main()
