"""Integration checks against an isolated real HTTP server, SQLite and Ollama."""
import datetime as dt
import http.cookiejar
import json
import threading
import uuid
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener

from backend import ai
from backend.server import create_server
from backend.store import Store, today
from tests.evaluate import write

def main():
    db = ai.ROOT/'data'/('http-'+uuid.uuid4().hex+'.sqlite3')
    checks = []
    try:
        with create_server(0,Store(db)) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            endpoint='http://127.0.0.1:%d' % server.server_port
            def client():
                return build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()))
            employee=client()
            other=client()
            def call(opener,path,data=None,csrf=True):
                h={'Content-Type':'application/json','Origin':endpoint}
                if csrf:
                    h['X-Legal-Desk']='1'
                request=Request(endpoint+path,None if data is None else json.dumps(data).encode(),h)
                try:
                    with opener.open(request,timeout=160) as response:
                        kind=response.headers.get_content_type()
                        return response.status,json.load(response) if kind=='application/json' else response.read()
                except HTTPError as e:
                    return e.code,json.load(e)
            def check(name, passed):
                checks.append(dict(name=name,passed=bool(passed)))
                print(name, 'PASS' if passed else 'FAIL',flush=True)
            try:
                check('frontend_asset',call(employee,'/')[0]==200 and call(employee,'/app.js')[0]==200)
                check('session_employee',call(employee,'/api/session')[1]['role']=='employee')
                check('both_ollama_models',all(call(employee,'/api/status')[1][m] for m in ('chat','embed')))
                check('curator_queue_protected',call(employee,'/api/queue')[0]==403)
                check('curator_export_protected',call(employee,'/api/export')[0]==403)
                check('foreign_origin_guard',call(employee,'/api/session',{'role':'curator'},False)[0]==403)
                check('restricted_and_expired_excluded',all(
                    d['document_id'] not in ('DEMO-restricted','DEMO-legacy')
                    for d in call(employee,'/api/docs')[1]))
                _,answer=call(employee,'/api/ask',dict(question='合同草案应如何提交审核？',language='zh'))
                check('live_cross_lingual_answer',answer.get('rule')=='E08' and
                      any(s['chunk_id']=='DEMO-approval-P1' for s in answer['sources']))
                _,r=call(employee,'/api/ask',dict(question='Пришла претензия от органа власти. Ответ нужен завтра.',language='ru'))
                check('urgent_delivery',r['state']=='delivered' and r['queue']=='urgent')
                call(other,'/api/session')
                check('request_owner_isolation',call(other,'/api/action',dict(id=r['id'],action='retry'))[0]==404)
                check('other_history_is_empty',call(other,'/api/history')[1]==[])
                check('invalid_feedback_excluded',call(employee,'/api/feedback',{})[0]==400 and
                      call(employee,'/api/analytics')[1]['participants']==0)
                check('curator_role',call(employee,'/api/session',dict(role='curator'))[1]['role']=='curator')
                check('queue_curator_view',any(a['id']==r['id'] for a in call(employee,'/api/queue')[1]))
                check('queue_close',call(employee,'/api/action',dict(id=r['id'],action='close_ticket',
                                                                   comment='Учебный разбор завершён.'))[1]['state']=='closed')
                check('empty_feedback_csv',len(call(employee,'/api/export')[1].splitlines())==1)
                d=dict(action='create',title='Учебная процедура контроля',terms='тест контроль control 审核',
                       ru='Откройте учебный раздел проверки.',zh='打开教学审核栏目。',en='Open the demo review section.',
                       category='C01',type='procedure',locator='п. 1',group='employee',
                       next_review=(dt.date.today()+dt.timedelta(days=30)).isoformat())
                status,created=call(employee,'/api/docs',d)
                version=created.get('version_id')
                check('curator_create_draft',status==200 and created.get('status')=='draft')
                def employee_sees():
                    return version in [v['version_id'] for v in call(other,'/api/docs')[1]]
                check('draft_filtered',not employee_sees())
                check('publish_requires_review',call(employee,'/api/docs',dict(action='publish',version=version))[0]==400)
                check('curator_review',call(employee,'/api/docs',dict(action='review',version=version))[1].get('status')=='review')
                check('curator_publish',call(employee,'/api/docs',dict(action='publish',version=version))[1].get('status')=='published'
                      and employee_sees())
                check('curator_suspend',call(employee,'/api/docs',dict(action='suspend',version=version))[1].get('status')=='suspended'
                      and not employee_sees())
            finally:
                server.shutdown()
                thread.join()
    except Exception as exc:
        checks.append(dict(name=type(exc).__name__+': '+str(exc),passed=False))
        print(type(exc).__name__,str(exc))
    finally:
        db.unlink(missing_ok=True)
    write('http',dict(date=dt.datetime.now().isoformat(),checks=checks))
    return int(not all(c['passed'] for c in checks))

if __name__=='__main__':
    raise SystemExit(main())
