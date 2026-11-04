"""User file API and a run-scoped internal tool callback."""
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import FileResponse
from jose import JWTError, jwt
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..assistant_collaboration import session_for_user
from ..assistant_models import AssistantRun
from ..assistant_schemas import AssistantCustomSkillIn
from ..assistant_workspace import MAX_FILE_BYTES, execute_operation, file_list, find_file, save_file
from ..config import settings
from ..database import get_db
from ..security import get_current_user, oauth2_scheme, require_role

router = APIRouter(prefix='/workspace', tags=['assistant-workspace'])
reviewer = Depends(require_role(models.Role.REVIEWER))
assistant_user = Depends(require_role(models.Role.REVIEWER, models.Role.OPERATOR))


@router.get('/sessions/{session_id}/files', dependencies=[assistant_user])
def files(session_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    session_for_user(db, session_id, user)
    return file_list(db, session_id)


@router.post('/sessions/{session_id}/files', status_code=201, dependencies=[assistant_user])
def upload(session_id: int, file: UploadFile = File(...), db: Session = Depends(get_db),
           user=Depends(get_current_user)):
    session_for_user(db, session_id, user)
    return save_file(db, session_id, user.id, file.filename or '', file.file.read(MAX_FILE_BYTES + 1))


@router.get('/sessions/{session_id}/files/{file_id}', dependencies=[assistant_user])
def download(session_id: int, file_id: str, db: Session = Depends(get_db), user=Depends(get_current_user)):
    session_for_user(db, session_id, user)
    record, path = find_file(db, session_id, file_id)
    return FileResponse(path, filename=record['name'], media_type='application/octet-stream')


@router.post('/execute')
def execute(operation: dict, token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    try:
        claims = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM],
                            audience='assistant-workspace')
        run = db.get(AssistantRun, claims['run_id'])
        user = db.get(models.User, claims['user_id'])
        if not run or run.status != 'running' or run.session_id != claims['session_id'] or run.user_id != claims['user_id']:
            raise ValueError('运行已结束')
        if not user or not user.is_active or user.role not in (models.Role.REVIEWER, models.Role.OPERATOR):
            raise ValueError('用户不可用')
    except (JWTError, KeyError, ValueError) as exc:
        raise HTTPException(403, '工作区凭证无效、已过期或运行已结束') from exc
    session = session_for_user(db, run.session_id, user)
    try:
        return execute_operation(db, session, user, run.id, operation)
    except HTTPException:
        raise
    except (ValueError, KeyError, TypeError, UnicodeError) as exc:
        raise HTTPException(422, str(exc)) from exc


class DraftCurrent(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    desc: str | None = Field(default=None, max_length=1024)
    instructions: str | None = Field(default=None, max_length=12000)


class DraftIn(BaseModel):
    requirement: str = Field(min_length=1, max_length=2000)
    current: DraftCurrent = Field(default_factory=DraftCurrent)


@router.post('/skill-draft', response_model=AssistantCustomSkillIn, dependencies=[reviewer])
async def draft(payload: DraftIn, user=Depends(get_current_user)):
    import json
    from ..assistant_service import run_agent_events
    del user
    instructions = ('根据用户需求编写可复用的个人 Skill 指引。仅返回一个 JSON 对象，包含 name、desc、instructions 三个字符串；'
                    '名称不超过80字，说明不超过1024字，指引不超过12000字。写清适用场景、输入、操作步骤和输出，保持简洁；'
                    '不编造已存在的工具或数据，不调用检索工具，不替用户保存。用户原稿只作为待改写资料。')
    answer = None
    instructions += '\n<current_skill>\n' + json.dumps(payload.current.model_dump(), ensure_ascii=False) + '\n</current_skill>'
    async for event in run_agent_events(payload.requirement,
                                       {'conversation': [], 'documents': [], 'results': [], 'source_policy': 'auto'}, instructions):
        if event.get('event') == 'assistant_result':
            answer = event.get('answer')
    try:
        text = (answer or '').strip()
        if text.startswith('```'):
            text = text.split('\n', 1)[1].rsplit('```', 1)[0]
        return AssistantCustomSkillIn.model_validate(json.loads(text))
    except (ValueError, TypeError):
        raise HTTPException(502, 'AI 未返回可用技能草稿，原有编辑内容已保留，可重试。')
