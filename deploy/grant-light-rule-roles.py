"""Apply only the six explicitly authorized grants to existing light demo people."""
import json,urllib.request,http.cookiejar
from pathlib import Path

def main():
 state=json.loads(Path('/etc/hbcn/light/native-business-accounts.json').read_text())
 mapping=json.loads(Path('/var/lib/hbcn/light/private/identity-map.private.json').read_text())
 jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),urllib.request.ProxyHandler({}))
 csrf='';origin='http://127.0.0.1:18333';base='http://127.0.0.1:18332'
 def request(path,body=None):
  nonlocal csrf
  headers={'Accept':'application/json'}
  if body is not None:headers.update({'Content-Type':'application/json','Origin':origin,'x-csrf-token':csrf})
  req=urllib.request.Request(base+path,headers=headers,data=json.dumps(body).encode() if body is not None else None)
  with opener.open(req,timeout=30) as response:value=json.load(response)
  if 'csrf' in value:csrf=value['csrf']
  return value
 request('/api/auth/session');admin=state['admin'];logged=request('/api/auth/login',{'username':admin['username'],'password':admin['password']})
 assert 'permission:manage' in logged['allowed_actions']
 before=request('/api/admin/access-grants')['items'];receipts=[]
 for shortcut,actions in [('maker',['rule:read','rule:propose','rule:trial']),('checker',['rule:read','rule:approve','rule:publish'])]:
  person=next(x['guarantee']['person_id'] for x in mapping if x['shortcut']==shortcut)
  for action in actions:
   old=next((x for x in before if x['personId']==person and x['action']==action and x['caseId'] is None),None)
   r=old or request('/api/admin/access-grants',{'personId':person,'action':action,'caseId':None,'reason':'Explicit user authorization 2026-12-05: existing isolated light demo Maker/Checker rule roles only'})
   receipts.append({'shortcut':shortcut,'person_id':person,'action':action,'id':r['id'],'already_present':bool(old)})
 after=request('/api/admin/access-grants')['items']
 assert all(any(x['id']==r['id'] and x['action']==r['action'] and x['personId']==r['person_id'] for x in after) for r in receipts)
 request('/api/auth/logout',{})
 receipt={'authorized_six_rule_grants':receipts,'accounts_created':0,'other_environments_changed':False,'existing_roles_preserved':True}
 p=Path('/var/lib/hbcn/light/deploy/rule-role-grants-20261205.json');p.write_text(json.dumps(receipt,indent=2));p.chmod(0o600)
 print(json.dumps(receipt))

if __name__=='__main__':main()
