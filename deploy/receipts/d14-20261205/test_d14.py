"""Isolated source/receipt/runtime-result tests. No product DB or network."""
import ast
import asyncio
import hashlib
import importlib.util
import json
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from sqlalchemy import create_engine, Integer, String, JSON
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, Session

ROOT = Path(__file__).parent
APP = ROOT / 'overlay/code/backend/app'

def funcs(path, names, env):
    module = ast.parse(path.read_text(encoding='utf-8'))
    selected = ast.Module(body=[n for n in module.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names], type_ignores=[])
    exec(compile(selected, str(path), 'exec'), env)
    return env

class Base(DeclarativeBase): pass
class User(Base):
    __tablename__='users'
    id: Mapped[int] = mapped_column(primary_key=True)
class Task(Base):
    __tablename__='tasks'
    id: Mapped[int] = mapped_column(primary_key=True)
    task_code: Mapped[str] = mapped_column(String)
    submitted_by: Mapped[int] = mapped_column(Integer)
class Document(Base):
    __tablename__='documents'
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(Integer)
    doc_code: Mapped[str] = mapped_column(String)
    pdf_file: Mapped[str] = mapped_column(String)
class AssistantRun(Base):
    __tablename__='runs'
    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String)
class AssistantEvent(Base):
    __tablename__='events'
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer)
    run_id: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON)
class AssistantMessage(Base):
    __tablename__='messages'
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[int] = mapped_column(Integer)
    role: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    citations: Mapped[list] = mapped_column(JSON)
class AssistantMessageAuthor(Base):
    __tablename__='authors'
    message_id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String)

def module(name, **attrs):
    mod = types.ModuleType(name)
    mod.__dict__.update(attrs)
    sys.modules[name] = mod
    return mod
module('d14app', __path__=[str(APP)])
module('d14app.assistant_models', AssistantRun=AssistantRun, AssistantEvent=AssistantEvent, AssistantMessageAuthor=AssistantMessageAuthor)
models=module('d14app.models', User=User, Document=Document, AssistantMessage=AssistantMessage)
module('d14app.assistant_collaboration', session_for_user=lambda *args:None)
def task_for_user(db,user,code):
    return db.query(Task).filter_by(task_code=code, submitted_by=user.id).first()
module('d14app.assistant_service', task_for_user=task_for_user)
module('d14app.business_review', __path__=[])
module('d14app.business_review.adapter', document_path=lambda value: Path(value) if value else None)
module('d14app.parsing', __path__=[])
module('d14app.parsing.cache', file_digest=lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest())
module('d14app.database', SessionLocal=lambda: (_ for _ in ()).throw(AssertionError('No product DB')))
module('d14app.privacy', __path__=[])
module('d14app.privacy.projection', Projection=None, load_projection=None, save_projection=None)
spec=importlib.util.spec_from_file_location('d14app.assistant_evidence', APP/'assistant_evidence.py')
ev=importlib.util.module_from_spec(spec);sys.modules[spec.name]=ev;spec.loader.exec_module(ev)
reader=funcs(APP/'assistant_business_reader.py', {'_json','_characters','_document_text_response'},
             {'json':json,'dt':__import__('datetime'),'hashlib':hashlib,'CHAR_SIZE':4000,'PAGE_SIZE':10})
class HTTPException(Exception):
    def __init__(self, status_code, detail): self.status_code=status_code;self.detail=detail
record=funcs(APP/'assistant_workspace.py', {'_record_read_sources'},
             {'AssistantRun':AssistantRun,'AssistantEvent':AssistantEvent,'HTTPException':HTTPException})['_record_read_sources']

class D14Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'original.pdf';self.path.write_bytes(b'isolated-original')
        self.engine=create_engine('sqlite:///:memory:');Base.metadata.create_all(self.engine);self.db=Session(self.engine)
        self.db.add_all([User(id=1),User(id=2),Task(id=9,task_code='2026-0009',submitted_by=1),
            Document(id=84,task_id=9,doc_code='PROFORMA_INVOICE-01',pdf_file=str(self.path)),
            AssistantRun(id='run',session_id=25,user_id=1,status='running')]);self.db.commit()
        self.scope={'run_id':'run','session_id':25,'user_id':1,'task_code':'2026-0009'}
        self.text='中😀English 原文合同货物' * 400
        self.row={'id':'PROFORMA_INVOICE-01:page:1:0','type':'document','doc_code':'PROFORMA_INVOICE-01',
                  'document_id':'84','pdf_file':str(self.path),'page':1,'source':'PROFORMA_INVOICE-01 · 第 1 页 · 原件文字层',
                  'text':self.text,'source_sha256':hashlib.sha256(self.path.read_bytes()).hexdigest()}
        self.meta={'document_id':'84','coverage':'partial','missing_pages':[2]}
        self.selector={'section':'document_text','doc_code':'PROFORMA_INVOICE-01','page':1}
    def tearDown(self): self.db.close();self.engine.dispose();self.tmp.cleanup()
    def response(self,**op): return reader['_document_text_response'](self.meta,[self.row],op,self.selector)
    def issue(self,**op):
        result=self.response(**op)
        refs=record(self.db,NS(id=25),self.db.get(User,1),'run',self.db.get(Task,9),result['_workspace_sources'])
        return result,[r['reference_id'] for r in refs]
    def resolve(self,refs,scope=None): return ev.resolve_workspace_evidence(refs,scope or self.scope,db=self.db)
    def test_partial_page_fragment_is_referencable_with_unicode_range(self):
        result,refs=self.issue(field_key='text',offset=100)
        self.assertIsNotNone(result['next_offset']);self.assertEqual(result['coverage'],'partial')
        src=self.resolve(refs)[0];self.assertEqual(src['text'],self.text[100:4100]);self.assertEqual(src['source_range']['start'],100)
        self.assertEqual(src['source_range']['end'],4100);self.assertEqual(src['content_sha256'],self.row['source_sha256'])
    def test_default_window_is_actual_text_not_only_a_descriptor(self):
        result,refs=self.issue();self.assertEqual(result['data'][0]['text'],self.text[:4000])
        self.assertEqual(result['data'][0]['continuation']['offset'],4000);self.assertEqual(len(self.resolve(refs)),1)
    def test_partial_json_does_not_pretend_to_be_plain_original(self):
        result=self.response(field_key='*');self.assertIsNotNone(result['next_offset'])
        self.assertEqual(result['_workspace_sources'],[]);self.assertEqual(result['text_continuation']['field_key'],'text')
    def test_complete_json_can_cite_its_fully_returned_text(self):
        self.row['text']='真实完整短片段';result,refs=self.issue(field_key='*')
        self.assertIsNone(result['next_offset']);self.assertEqual(self.resolve(refs)[0]['text'],self.row['text'])
    def test_missing_source_sha_and_empty_text_issue_no_evidence(self):
        self.row['source_sha256']=None;self.assertEqual(self.response()['_workspace_sources'],[])
        self.row['source_sha256']='a'*64;self.row['text']=' ';self.assertEqual(self.response()['_workspace_sources'],[])
    def test_cross_run_session_user_and_task_rejected(self):
        _,refs=self.issue()
        for key,value in [('run_id','other'),('session_id',26),('user_id',2),('task_code','other')]:
            with self.subTest(key=key):self.assertEqual(self.resolve(refs,{**self.scope,key:value}),[])
    def test_replaced_removed_or_moved_document_rejected(self):
        _,refs=self.issue();self.path.write_bytes(b'new version');self.assertEqual(self.resolve(refs),[])
        self.path.write_bytes(b'isolated-original');doc=self.db.get(Document,84);doc.task_id=10;self.db.commit();self.assertEqual(self.resolve(refs),[])
        self.path.unlink();self.assertEqual(self.resolve(refs),[])
    def test_forged_text_span_or_user_receipt_rejected(self):
        _,refs=self.issue();row=self.db.get(AssistantEvent,int(refs[0][1:]));original=json.loads(json.dumps(row.payload))
        for mutate in [lambda p:p['source'].update(text='fabricated'),lambda p:p['source']['source_range'].update(end=99999),lambda p:p.update(user_id=2)]:
            payload=json.loads(json.dumps(original));mutate(payload);row.payload=payload;self.db.commit();self.assertEqual(self.resolve(refs),[])
    def test_missing_legacy_receipt_cannot_be_backfilled(self):
        self.db.add(AssistantEvent(id=71,session_id=25,run_id='run',payload={'event':'tool','tool':{'name':'file_workspace','status':'completed'}}));self.db.commit()
        self.assertEqual(self.resolve(['W71','W999','E1',{'reference_id':'W71'}]),[])
    def test_record_rejects_other_actor_or_finished_run(self):
        with self.assertRaises(HTTPException):record(self.db,NS(id=25),self.db.get(User,2),'run',self.db.get(Task,9),[self.row])
        self.db.get(AssistantRun,'run').status='completed';self.db.commit()
        with self.assertRaises(HTTPException):record(self.db,NS(id=25),self.db.get(User,1),'run',self.db.get(Task,9),[self.row])
    def test_E_and_W_citations_keep_order_private_origin_and_UI_anchors(self):
        _,refs=self.issue();sources=self.resolve(refs)
        e=ev.prepare_evidence([{'id':'personal','type':'document','text':'private','source':'private','library':'personal'}],[])
        answer,evidence=(f'合同 [{refs[0]}] 对照 [E1]',e+sources)
        citations,valid=ev.cited_sources(answer,evidence,tool_used=True)
        self.assertTrue(valid);self.assertTrue(re.fullmatch(r'W\d+',citations[0]['reference_id']))
        self.assertEqual(citations[0]['workspace_reference_id'],refs[0]);self.assertEqual(citations[0]['document_id'],'84')
        self.assertEqual(citations[0]['pdf_file'],str(self.path));self.assertEqual(citations[1]['library'],'personal')
        self.assertFalse(ev.cited_sources('伪造 [W999]',evidence,tool_used=True)[1])
        self.assertFalse(ev.cited_sources('[E1]',evidence,tool_used=False)[1])
    def test_reading_alone_does_not_cite(self):
        _,refs=self.issue();sources=self.resolve(refs)
        answer,evidence=('没有标记的回答',sources)
        self.assertEqual(ev.cited_sources(answer,evidence,tool_used=True),([],True))
    def test_unchanged_adoption_gate_accepts_provenance_and_rejects_old_or_private(self):
        _,refs=self.issue();answer,evidence=(f'节选 [{refs[0]}]',self.resolve(refs))
        citations,valid=ev.cited_sources(answer,evidence,tool_used=True);self.assertTrue(valid)
        self.db.add_all([AssistantEvent(session_id=25,run_id='run',payload={'event':'task_context','task_code':'2026-0009'}),
            AssistantMessage(id=71,session_id=25,role='assistant',status='completed',citations=citations),
            AssistantMessageAuthor(message_id=71,run_id='run')]);self.db.get(AssistantRun,'run').status='completed';self.db.commit()
        origin=funcs(ROOT/'support/code/backend/app/routers/tasks.py',{'_assistant_field_origin'},
            {'__package__':'d14app.routers','models':models,'HTTPException':HTTPException,'deepcopy':__import__('copy').deepcopy})['_assistant_field_origin']
        update=NS(assistant_session_id=25,assistant_message_id=71)
        result=origin(self.db,self.db.get(User,1),'2026-0009',update)
        self.assertEqual(result['citations'][0]['workspace_reference_id'],refs[0])
        message=self.db.get(AssistantMessage,71);message.citations=[];self.db.commit()
        with self.assertRaisesRegex(HTTPException,''): origin(self.db,self.db.get(User,1),'2026-0009',update)
        message.citations=[{**citations[0],'library':'personal'}];self.db.commit()
        with self.assertRaises(HTTPException): origin(self.db,self.db.get(User,1),'2026-0009',update)
    def test_runtime_result_through_real_backend_generator(self):
        _,refs=self.issue();answer=f'货物来自本页节选 [{refs[0]}]'
        events=[{'event':'tool','tool':{'name':'file_workspace','status':'completed'}},
                {'event':'assistant_result','answer':answer,'workspace_evidence':refs}]
        class Response:
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def raise_for_status(self): pass
            async def aiter_lines(self):
                for item in events: yield 'data: '+json.dumps(item)
        class Client:
            def __init__(self,**kwargs):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            def stream(self,*args,**kwargs):return Response()
        async def ready(*args):return {'ready':True,'workspace_protocol':1,'business_reader_protocol':1}
        def no_config(context):raise ValueError('No knowledge provider in isolated test')
        env={'__package__':'d14app','AsyncIterator':__import__('typing').AsyncIterator,'Any':__import__('typing').Any,
            'ASSISTANT_PROTOCOL':2,'ASSISTANT_INSTRUCTIONS':'test','sdk_configured':lambda:True,'ASSISTANT_RUN_TIMEOUT_SECONDS':60,'RUN_TRANSPORT_MARGIN_SECONDS':1,
            'httpx':NS(Timeout=lambda *a,**k:None,AsyncClient=Client,TimeoutException=TimeoutError),
            'runtime_readiness':ready,'settings':NS(ASSISTANT_RUNTIME_URL='invalid-isolated',ASSISTANT_RUNTIME_TOKEN='unused'),
            'knowledge_config':no_config,'search_evidence':lambda *a:[],'prepare_evidence':ev.prepare_evidence,
            'knowledge_evidence':lambda raw,config,base:base,'resolve_workspace_evidence':lambda ids,scope:self.resolve(ids,scope),
            'cited_sources':ev.cited_sources,
            'json':json,'datetime':__import__('datetime').datetime,'timezone':__import__('datetime').timezone,
            'run_transport_timeout':lambda *a:None,'_safe_final_answer':lambda answer:answer or None,
            'logger':NS(exception=lambda *a:__import__('traceback').print_exc())}
        func=funcs(APP/'assistant_service.py',{'run_agent_events'},env)['run_agent_events']
        async def collect():return [e async for e in func('原文是什么',{'workspace':{'task_code':'2026-0009'},'_workspace_scope':self.scope})]
        result=asyncio.run(collect());final=[e for e in result if e['event']=='assistant_result'][-1]
        self.assertEqual(len(final['citations']),1);self.assertIn('[W',final['answer'])
        # Old/model-only claim has no server receipt and cannot yield citations.
        events[-1]={'event':'assistant_result','answer':'声称看了原件 [W71]','workspace_evidence':['W71']}
        final=[e for e in asyncio.run(collect()) if e['event']=='assistant_result'][-1]
        self.assertIsNone(final['answer']);self.assertEqual(final['citations'],[])

if __name__=='__main__': unittest.main(verbosity=2)


