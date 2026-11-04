"""Isolated API/Excel tests. No live DB, browser, model or cloud calls."""
import io
import asyncio
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from app import models
from app.assistant_collaboration import admit_run
from app.assistant_models import AssistantRun
from app.assistant_schemas import AssistantChatIn
from app.assistant_service import stream_assistant
from app.assistant_workspace import workspace_context
from app.security import create_access_token
from tests import test_assistant_api as baseline


def template():
    wb = Workbook()
    sheet = wb.active
    sheet.title = '贷款信息'
    sheet.merge_cells('A1:D1')
    sheet['A1'] = '贷款信息表'
    sheet['A2'], sheet['A3'], sheet['A4'] = '借款人', '提款金额', '账号'
    sheet['B3'].number_format = '#,##0.00'
    sheet['B2'].font = Font(bold=True, color='FF0000')
    sheet['B2'].fill = PatternFill('solid', fgColor='FFFF00')
    sheet['B5'] = '=B3*2'
    sheet.column_dimensions['B'].width = 25
    sheet.print_area = 'A1:D8'
    stream = io.BytesIO()
    wb.save(stream)
    return stream.getvalue()


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        baseline.AssistantApiTests.setUp(self)
        self.files_temp = tempfile.TemporaryDirectory()
        self.root_patch = patch('app.assistant_workspace.WORKSPACE_ROOT', Path(self.files_temp.name))
        self.root_patch.start()
        self.room = self.client.post('/api/assistant/v1/sessions', headers=self.reviewer_headers,
                                    json={'task_code': 'REVIEWER-ONLY'}).json()['id']
        self.base = f'/api/assistant/v1/workspace/sessions/{self.room}/files'
        with self.session_factory() as db:
            other = models.User(username='file-other', display_name='另一位专家',
                                hashed_password='unused', role=models.Role.REVIEWER)
            db.add(other); db.commit(); self.other_id = other.id
        self.other_headers = {'Authorization': 'Bearer ' + create_access_token('file-other', 'reviewer')}

    def tearDown(self):
        self.root_patch.stop()
        self.files_temp.cleanup()
        baseline.AssistantApiTests.tearDown(self)

    def upload(self):
        data = template()
        response = self.client.post(self.base, headers=self.reviewer_headers,
                                    files={'file': ('模板.xlsx', data)})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json(), data

    def capability(self, actor=None):
        with self.session_factory() as db:
            user = db.get(models.User, actor or self.reviewer_id)
            session = db.get(models.AssistantSession, self.room)
            run, _ = admit_run(db, user, session, AssistantChatIn(content='填写模板', client_message_id='workspace-test'))
            context = workspace_context(db, session.id, user.id, run.id)
            return run.id, {'Authorization': 'Bearer ' + context['token']}

    def execute(self, headers, **operation):
        return self.client.post('/api/assistant/v1/workspace/execute', headers=headers, json=operation)

    def test_real_xlsx_roundtrip_keeps_original_format_and_missing_fields(self):
        original, data = self.upload()
        run_id, headers = self.capability()
        facts = self.execute(headers, action='read_business', section='task').json()['data']
        self.assertEqual(facts['borrower'], 'Example Borrower')
        read = self.execute(headers, action='read_file', file_id=original['id']).json()
        self.assertIn('A1:D1', read['merged_ranges'])
        self.assertEqual(read['rows'][4]['cells']['B5'], '=B3*2')
        response = self.execute(headers, action='fill_excel', file_id=original['id'],
            edits=[{'sheet':'贷款信息','cell':'B2','value':facts['borrower'],'source':'task.borrower'},
                   {'sheet':'贷款信息','cell':'B3','value':100.25,'source':'测试数据'},
                   {'sheet':'贷款信息','cell':'B4','value':'001234','source':'附件账号'},
                   {'sheet':'贷款信息','cell':'B6','value':'2026-11-01','value_type':'date','source':'用户日期'},
                   {'sheet':'贷款信息','cell':'B1','value':'不能写合并从属格'}],
            missing=['贷款到期日'])
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result['written_count'], 4)
        self.assertEqual(len(result['errors']), 1)
        self.assertEqual(result['missing'], ['贷款到期日'])
        downloaded = self.client.get(self.base + '/' + result['file']['id'], headers=self.reviewer_headers)
        self.assertEqual(downloaded.status_code, 200)
        wb = load_workbook(io.BytesIO(downloaded.content)); sheet = wb.active
        self.assertEqual(sheet['B2'].value, 'Example Borrower')
        self.assertEqual(sheet['B3'].value, 100.25)
        self.assertEqual(sheet['B4'].value, '001234')
        self.assertEqual(sheet['B4'].data_type, 's')
        self.assertEqual(sheet['B5'].value, '=B3*2')
        self.assertEqual(sheet['B6'].value, dt.datetime(2026,11,1))
        self.assertTrue(sheet['B2'].font.bold)
        self.assertEqual(sheet['B2'].fill.fgColor.rgb, '00FFFF00')
        self.assertEqual(sheet['B3'].number_format, '#,##0.00')
        self.assertEqual(sheet.column_dimensions['B'].width, 25)
        self.assertIn('A1:D1', sheet.merged_cells)
        self.assertTrue(wb.calculation.fullCalcOnLoad)
        wb.close()
        self.assertEqual(self.client.get(self.base + '/' + original['id'], headers=self.reviewer_headers).content, data)
        files = self.client.get(self.base, headers=self.reviewer_headers).json()
        self.assertEqual(files[-1]['run_id'], run_id)
        self.assertEqual(files[-1]['parent_id'], original['id'])
        self.assertEqual(files[-1]['receipt']['written'][0]['source'], 'task.borrower')

    def test_file_acl_follows_invitation_and_revocation(self):
        original, _ = self.upload()
        url = self.base + '/' + original['id']
        self.assertEqual(self.client.get(url, headers=self.other_headers).status_code, 404)
        invited = self.client.post(f'/api/assistant/v1/sessions/{self.room}/members',
                                  headers=self.reviewer_headers, json={'user_id': self.other_id})
        self.assertEqual(invited.status_code, 201, invited.text)
        self.assertEqual(self.client.get(url, headers=self.other_headers).status_code, 200)
        _, capability = self.capability(self.other_id)
        self.client.delete(f'/api/assistant/v1/sessions/{self.room}/members/{self.other_id}', headers=self.reviewer_headers)
        self.assertEqual(self.client.get(url, headers=self.other_headers).status_code, 404)
        self.assertEqual(self.execute(capability, action='list_files').status_code, 403)
        self.assertEqual(self.client.get(self.base, headers=self.operator_headers).status_code, 404)

    def test_capability_is_not_login_token_and_finished_run_is_denied(self):
        self.upload()
        run_id, headers = self.capability()
        self.assertEqual(self.client.get(self.base, headers=headers).status_code, 401)
        self.assertEqual(self.execute(self.reviewer_headers, action='list_files').status_code, 403)
        with self.session_factory() as db:
            db.get(AssistantRun, run_id).status = 'cancelled'; db.commit()
        self.assertEqual(self.execute(headers, action='list_files').status_code, 403)

    def test_corrupt_workbook_and_path_outside_session_do_not_escape(self):
        result = self.client.post(self.base, headers=self.reviewer_headers, files={'file':('bad.xlsx',b'not xlsx')})
        self.assertEqual(result.status_code, 422)
        self.upload(); _, headers = self.capability()
        self.assertEqual(self.execute(headers, action='read_file', file_id='../secret').status_code, 404)
        foreign = self.client.post('/api/assistant/v1/sessions', headers=self.other_headers,json={}).json()['id']
        another = self.client.post(f'/api/assistant/v1/workspace/sessions/{foreign}/files', headers=self.other_headers,
                                   files={'file':('data.txt',b'private')}).json()
        self.assertEqual(self.execute(headers, action='read_file',file_id=another['id']).status_code, 404)

    def test_excel_pagination_does_not_silently_drop_wide_or_long_rows(self):
        wb = Workbook(); wb.active['A1'] = 'first'; wb.active['U51'] = 'last'
        stream = io.BytesIO();wb.save(stream)
        upload = self.client.post(self.base,headers=self.reviewer_headers,files={'file':('wide.xlsx',stream.getvalue())}).json()
        _, headers = self.capability()
        first = self.execute(headers, action='read_file',file_id=upload['id']).json()
        self.assertEqual((first['next_start'],first['next_column']),(50,20))
        last = self.execute(headers, action='read_file',file_id=upload['id'],start=50,start_column=20).json()
        self.assertEqual(last['rows'][0]['cells']['U51'],'last')
        self.assertIsNone(last['next_start']);self.assertIsNone(last['next_column'])

    def test_skill_copy_is_private_and_does_not_modify_public_source(self):
        library = '/api/assistant/v1/skill-library'
        source = self.client.get(library + '/excel-template-fill', headers=self.reviewer_headers).json()
        self.assertEqual(source['name'], 'Excel 模板自动填写')
        created = self.client.post(library+'/custom',headers=self.reviewer_headers,
            json={'name':'我的填表方法','desc':source['desc'],'instructions':source['instructions']}).json()
        self.assertEqual(self.client.get(library + '/' + created['id'],headers=self.other_headers).status_code,404)
        self.client.put(library+'/custom/'+created['id'],headers=self.reviewer_headers,
            json={'name':'改名后的方法','desc':'个人专用','instructions':'新的指引','expected_revision':1})
        self.assertEqual(self.client.get(library+'/excel-template-fill',headers=self.reviewer_headers).json(),source)

    def test_ai_draft_failure_does_not_save_partial_skill(self):
        async def success(*args):
            yield {'event':'assistant_result','answer':json.dumps({'name':'填表','desc':'匹配数据','instructions':'先读取模板，再批量填写。'},ensure_ascii=False)}
        async def failure(*args):
            yield {'event':'assistant_result','answer':None}
        endpoint = '/api/assistant/v1/workspace/skill-draft'
        with patch('app.assistant_service.run_agent_events',success):
            response = self.client.post(endpoint,headers=self.reviewer_headers,json={'requirement':'帮我写 Excel 技能'})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['name'],'填表')
        with patch('app.assistant_service.run_agent_events',failure):
            self.assertEqual(self.client.post(endpoint,headers=self.reviewer_headers,json={'requirement':'帮我写'}).status_code,502)
        library = self.client.get('/api/assistant/v1/skill-library',headers=self.reviewer_headers).json()
        self.assertFalse(any(row.get('is_custom') for row in library))

    def test_chat_receives_scoped_workspace_context(self):
        self.upload();run_id,_ = self.capability()
        captured = {}
        async def agent(message, context, instructions):
            captured.update(context)
            yield {'event':'assistant_result','answer':'已读取附件目录。','citations':[]}
        async def collect(stream):
            return [event async for event in stream]
        with self.session_factory() as db:
            user = db.get(models.User,self.reviewer_id)
            session = db.get(models.AssistantSession,self.room)
            with patch('app.assistant_service.run_agent_events',agent):
                asyncio.run(collect(stream_assistant(db,user,session,'填表',None,run_id=run_id)))
        self.assertIn('workspace',captured)
        self.assertIn('模板.xlsx',str(captured['workspace']['files']))
