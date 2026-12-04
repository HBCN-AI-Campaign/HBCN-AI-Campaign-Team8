"""Local one-site workbench: explicit identity mapping, native workflow authorities."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from http.cookies import SimpleCookie
from urllib.parse import urlsplit
import httpx
import json
import os
import mimetypes
import secrets
import threading
import time

ROOT = Path(__file__).resolve().parent
def configured_url(name, default, *, origin=False):
    value = os.environ.get(name, default).strip().rstrip('/')
    parsed = urlsplit(value)
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or any(c.isspace() for c in value)
            or (origin and parsed.path)):
        raise ValueError(f'Invalid {name}')
    try:
        parsed.port
    except ValueError:
        raise ValueError(f'Invalid {name}') from None
    return value


HOST = os.environ.get('LIGHT_PORTAL_HOST', '127.0.0.1').strip()
PORT = int(os.environ.get('LIGHT_PORTAL_PORT', '5190'))
if not HOST or any(c.isspace() for c in HOST) or not 1 <= PORT <= 65535:
    raise ValueError('Invalid portal listen address')
PRIVATE = Path(os.environ.get('LIGHT_PORTAL_PRIVATE_DIR', 'C:/Users/28462/AppData/Local/HBCN/light-merge-20261203'))
ORIGIN = configured_url('LIGHT_PORTAL_ORIGIN', 'http://127.0.0.1:5190', origin=True)
LOAN_API_BASE = configured_url('LIGHT_LOAN_API_BASE', 'http://127.0.0.1:8020')
GUARANTEE_API_BASE = configured_url('LIGHT_GUARANTEE_API_BASE', 'http://127.0.0.1:8022')
GUARANTEE_ORIGIN = configured_url('LIGHT_GUARANTEE_ORIGIN', 'http://127.0.0.1:5192', origin=True)
DIST_DIRS = {
    'loan': Path(os.environ.get('LIGHT_LOAN_DIST_DIR', str(PRIVATE / 'mounted-loan'))),
    'guarantee': Path(os.environ.get('LIGHT_GUARANTEE_DIST_DIR', str(PRIVATE / 'mounted-guarantee'))),
}
SESSIONS = {}
LOCK = threading.RLock()
COOKIE = 'crossborder_session'


def login_identity(payload):
    mappings = json.loads((PRIVATE / 'identity-map.private.json').read_text(encoding='utf-8-sig'))
    shortcut = next((row for row in mappings if row['shortcut'] == payload.get('shortcut')), None)
    username = shortcut['loan']['username'] if shortcut else payload.get('username', '')
    password = shortcut['loan']['password'] if shortcut else payload.get('password', '')
    with httpx.Client(timeout=45) as client:
        response = client.post(LOAN_API_BASE + '/api/auth/login', data={'username':username,'password':password})
        response.raise_for_status()
        token = response.json()['access_token']
        response = client.get(LOAN_API_BASE + '/api/auth/me', headers={'Authorization':'Bearer '+token})
        response.raise_for_status()
        identity = response.json()
    mapping = next((row for row in mappings if row['loan']['user_id'] == identity.get('user_id') and row['loan']['role'] == identity.get('role')), None)
    if mapping is None:
        raise ValueError('identity_not_mapped')
    native = httpx.Client(timeout=httpx.Timeout(900, connect=30))
    try:
        response = native.get(GUARANTEE_API_BASE + '/api/auth/session'); response.raise_for_status()
        csrf = response.json()['csrf']
        target = mapping['guarantee']
        response = native.post(GUARANTEE_API_BASE + '/api/auth/login', json={'username':target['username'],'password':target['password']},
            headers={'Origin':GUARANTEE_ORIGIN,'x-csrf-token':csrf})
        response.raise_for_status()
        body = response.json(); user = body['user']
        if (user['accountId'] != target['account_id'] or user['personId'] != target['person_id']
                or user['businessRole'] != target['business_role'] or user.get('mustChangePassword')
                or not set(target['required_actions']).issubset(body['allowed_actions'])):
            raise ValueError('native_identity_mismatch')
        return {'loan_token':token,'loan':identity,'native':native,'native_csrf':body['csrf'],
                'label':mapping['label'],'expires':time.time()+7200}
    except Exception:
        try:
            if 'body' in locals() and body.get('authenticated'):
                native.post(GUARANTEE_API_BASE + '/api/auth/logout',json={},headers={'Origin':GUARANTEE_ORIGIN,'x-csrf-token':body['csrf']})
        finally:
            native.close()
        raise


def prefill_loan_identity(payload):
    """Expose only the requested loan demo identity for visible form prefill."""
    role = payload.get('shortcut') if isinstance(payload, dict) else None
    expected_role = {'maker':'operator','checker':'reviewer'}.get(role)
    if not expected_role: raise ValueError('shortcut_not_allowed')
    mappings = json.loads((PRIVATE / 'identity-map.private.json').read_text(encoding='utf-8-sig'))
    row = next((item for item in mappings if item.get('shortcut') == role
                and item.get('loan',{}).get('role') == expected_role), None)
    loan = row.get('loan',{}) if row else {}
    username, password = loan.get('username'), loan.get('password')
    if not username or not password: raise ValueError('identity_not_mapped')
    return {'username':username,'password':password}



def close_session(session):
    try:
        session['native'].post(GUARANTEE_API_BASE + '/api/auth/logout',json={},
            headers={'Origin':GUARANTEE_ORIGIN,'x-csrf-token':session['native_csrf']})
    finally:
        session['native'].close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def do_GET(self): self.handle_request()
    def do_POST(self): self.handle_request()
    def do_PUT(self): self.handle_request()
    def do_PATCH(self): self.handle_request()
    def do_DELETE(self): self.handle_request()

    def respond(self,status,data,headers=None):
        payload = json.dumps(data,ensure_ascii=False).encode() if isinstance(data,(dict,list)) else data
        self.send_response(status)
        self.send_header('Content-Type','application/json' if isinstance(data,(dict,list)) else 'text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(payload)))
        self.send_header('Cache-Control','no-store')
        for key,value in (headers or {}).items(): self.send_header(key,value)
        self.end_headers(); self.wfile.write(payload)

    def session(self):
        cookie=SimpleCookie()
        try: cookie.load(self.headers.get('Cookie',''))
        except Exception: return None,None
        sid=cookie[COOKIE].value if COOKIE in cookie else ''
        with LOCK:
            session=SESSIONS.get(sid)
        if not session or session['expires'] < time.time(): return None,None
        return sid,session

    def handle_request(self):
        path=urlsplit(self.path).path
        if self.command not in ('GET','HEAD') and self.headers.get('Origin') != ORIGIN:
            self.respond(403,{'detail':'请从本站操作'});return
        if path == '/api/login' and self.command == 'POST':
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 2048: raise ValueError('size')
                session=login_identity(json.loads(self.rfile.read(length)))
                previous,prior=self.session()
                if prior:
                    with LOCK: SESSIONS.pop(previous,None)
                    close_session(prior)
                sid=secrets.token_urlsafe(40)
                with LOCK: SESSIONS[sid]=session
                self.respond(200,{'authenticated':True,'label':session['label']},
                    {'Set-Cookie':f'{COOKIE}={sid}; HttpOnly; SameSite=Strict; Path=/; Max-Age=7200'})
            except Exception:
                self.respond(401,{'detail':'登录未完成，请核对账号或稍后重试。'})
            return
        if path == '/api/login/prefill' and self.command == 'POST':
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 256: raise ValueError('size')
                credentials=prefill_loan_identity(json.loads(self.rfile.read(length)))
                self.respond(200,credentials,{'Vary':'Origin'})
            except Exception:
                self.respond(400,{'detail':'该演示角色暂不可用。'},{'Vary':'Origin'})
            return
        sid,session=self.session()
        if path == '/api/session':
            if not session: self.respond(401,{'authenticated':False});return
            identity=session['loan']
            self.respond(200,{'authenticated':True,'label':session['label'],
                'loan':{'role':identity['role'],'user_id':identity['user_id'],'display_name':session['label']}});return
        if path == '/api/logout' and self.command == 'POST':
            if session:
                with LOCK: SESSIONS.pop(sid,None)
                try: close_session(session)
                except Exception: pass
            self.respond(200,{'authenticated':False},{'Set-Cookie':f'{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'});return
        for business,api_base in [('loan',LOAN_API_BASE),('guarantee',GUARANTEE_API_BASE)]:
            prefix='/'+business+'/'
            if not path.startswith(prefix): continue
            relative=self.path[len(prefix):]
            if relative.startswith(('api/','uploads/','pdf/')):
                if not session: self.respond(401,{'detail':'登录已失效，请返回工作台登录。'});return
                if relative.split('?')[0] in ('api/auth/login','api/auth/logout'):
                    self.respond(403,{'detail':'请在统一工作台登录或退出。'});return
                self.proxy(business,api_base,'/'+relative,session);return
            self.static(DIST_DIRS[business],relative);return
        if path.startswith('/api/'):
            self.respond(404,{'detail':'接口不存在'});return
        self.static(ROOT,self.path.lstrip('/') or 'index.html')

    def static(self,root,relative):
        root=root.resolve(); path=(root/urlsplit(relative).path).resolve()
        if root not in path.parents and path != root:
            self.respond(404,{'detail':'文件不存在'});return
        if not path.is_file():
            if Path(relative).suffix: self.respond(404,{'detail':'文件不存在'});return
            path=root/'index.html'
        try: data=path.read_bytes()
        except OSError: self.respond(503,{'detail':'页面正在准备，请稍后刷新。'});return
        self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
        self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(data)

    def proxy(self,business,api_base,path,session):
        body=self.rfile.read(int(self.headers.get('Content-Length','0'))) if self.command not in ('GET','HEAD') else None
        headers={key:value for key,value in self.headers.items() if key.lower() in {'content-type','accept','range','if-range'}}
        if business=='loan': headers['Authorization']='Bearer '+session['loan_token']
        else:
            headers['Origin']=GUARANTEE_ORIGIN
            headers['x-csrf-token']=session['native_csrf']
        client=session['native'] if business=='guarantee' else httpx.Client(timeout=httpx.Timeout(900,connect=30))
        try:
            with client.stream(self.command,api_base+path,content=body,headers=headers) as response:
                self.send_response(response.status_code)
                content_type=response.headers.get('Content-Type','application/octet-stream')
                self.send_header('Content-Type',content_type)
                self.send_header('Cache-Control','no-store')
                for key in ('Content-Disposition','Content-Range','Accept-Ranges','X-Oss-Version-Id','X-Oss-Request-Id'):
                    if key in response.headers:self.send_header(key,response.headers[key])
                self.send_header('Connection','close');self.end_headers();self.close_connection=True
                for chunk in response.iter_bytes():
                    self.wfile.write(chunk);self.wfile.flush()
        except (httpx.HTTPError, OSError):
            self.close_connection=True
        finally:
            if business=='loan':client.close()

    def log_message(self,fmt,*args):
        # Method/status only: queries can contain original source quotations.
        print(self.command,urlsplit(self.path).path,flush=True)

if __name__=='__main__':
    ThreadingHTTPServer((HOST,PORT),Handler).serve_forever()
