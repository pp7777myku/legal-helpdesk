import argparse
import csv
import datetime as dt
import io
import json
import re
import secrets
import statistics
import sys
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from . import ai, retrieval
from .store import Store, CATEGORIES, jd, make_doc, now, today
from .workflow import Workflow, VERSION, hit

STATIC = {'/':('index.html','text/html'), '/app.js':('app.js','text/javascript'),
          '/i18n.js':('i18n.js','text/javascript'), '/style.css':('style.css','text/css')}
FIELDS = ('participant','date','task','completed','ease','rating','comments','problems','suggestions')

def clean(data, key, limit, required=False):
    value = data.get(key,'')
    if not isinstance(value,str) or len(value)>limit or required and not value.strip():
        raise ValueError('invalid_input')
    return value.strip()

def pick(data,key,values,default=''):
    value = clean(data,key,40)
    if not value and default in values:
        return default
    if value not in values:
        raise ValueError('invalid_input')
    return value

def course_report():
    out = {}
    for name in ('unit','live','http','browser'):
        path = ai.ROOT / 'results' / (name + '.json')
        try:
            out[name] = json.loads(path.read_text(encoding='utf-8'))
        except (OSError,ValueError):
            pass
    return out

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self,status,data,kind='application/json',extra=None):
        if kind == 'application/json':
            data = jd(data).encode()
        self.send_response(status)
        self.send_header('Content-Type',kind+'; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        if extra:
            self.send_header(*extra)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError):
            pass

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def dispatch(self, post):
        try:
            self.handle_call(post)
        except KeyError:
            self.send(404,{'error':'not_found'})
        except PermissionError:
            self.send(403,{'error':'forbidden'})
        except (ValueError,TypeError,OverflowError):
            self.send(400,{'error':'invalid_input'})
        except ai.AIError as exc:
            self.send(503,{'error':str(exc)})
        except Exception as exc:
            print('Request handling error:',type(exc).__name__,file=sys.stderr,flush=True)
            self.send(500,{'error':'server_error'})

    def handle_call(self,post):
        app = self.server
        host = self.headers.get('Host')
        permitted = ('127.0.0.1:'+str(app.server_port),'localhost:'+str(app.server_port))
        if host not in permitted:
            raise PermissionError
        uri = urlsplit(self.path)
        if not post and uri.path in STATIC:
            file,kind = STATIC[uri.path]
            return self.send(200,(ai.ROOT/'frontend'/file).read_bytes(),kind)
        if post:
            if self.headers.get('X-Legal-Desk') != '1' or self.headers.get('Origin','http://'+host) != 'http://'+host:
                raise PermissionError
            size = int(self.headers.get('Content-Length','0'))
            if not 0 < size <= 28000 or self.headers.get_content_type() != 'application/json':
                raise ValueError
            data = json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError
        else:
            data = {}
        cookie = SimpleCookie(self.headers.get('Cookie',''))
        token = cookie['ld_session'].value if 'ld_session' in cookie else ''
        with app.store.db() as db:
            session = db.execute('SELECT owner,role FROM sessions WHERE token=?',(token,)).fetchone()
        owner,role = tuple(session) if session else ('','employee')
        if uri.path == '/api/session' and (post or not owner):
            owner = owner or secrets.token_hex(16)
            role = pick(data,'role',('employee','curator'),'employee')
            token = secrets.token_urlsafe(24)
            with app.store.db() as db:
                db.execute('DELETE FROM sessions WHERE token=?',(cookie['ld_session'].value if 'ld_session' in cookie else '',))
                db.execute('INSERT INTO sessions VALUES(?,?,?)',(token,owner,role))
            return self.send(200,{'role':role},extra=('Set-Cookie','ld_session='+token+'; Path=/; HttpOnly; SameSite=Strict; Max-Age=2592000'))
        if not owner:
            raise PermissionError
        result = self.post(uri.path, data, owner, role) if post else self.get(uri,owner,role)
        if uri.path == '/api/export':
            return self.send(200,result.encode('utf-8-sig'),'text/csv',
                             ('Content-Disposition','attachment; filename=feedback.csv'))
        self.send(200,result)

    def get(self,uri,owner,role):
        app = self.server
        store = app.store
        route = uri.path
        if route == '/api/session':
            return {'role':role}
        if route == '/api/status':
            with store.db() as db:
                count = db.execute("SELECT COUNT(*) FROM vectors WHERE model LIKE ?",(ai.SETTINGS['embedding']+'@%',)).fetchone()[0]
            return dict(ai.status(), version=VERSION, settings=ai.SETTINGS,
                        indexed=count, docs=len(store.docs(role)), faults=sorted(app.faults) if role=='curator' else [])
        if route == '/api/history':
            return [store.display(r,role) for r in store.history(owner)]
        if route == '/api/docs':
            query = parse_qs(uri.query).get('q',[''])[0][:300]
            docs = store.docs(role,eligible=role!='curator')
            if query:
                docs = [d for d in docs if all(w.casefold() in (d['title']+' '+d['terms']+' '+d['version_id']).casefold() for w in query.split())]
            with store.db() as db:
                cached = {(r[0],r[1]): r[2] for r in db.execute("SELECT chunk,hash,model FROM vectors WHERE model LIKE ?",
                                                               (ai.SETTINGS['embedding']+'@%',))}
            for d in docs:
                for c in d['chunks']:
                    c['embedding_ref'] = cached.get((c['chunk_id'],ai.digest(d['title']+'\n'+c['text']['ru'])), '')
                    if role != 'curator' and hit(' '.join(c['text'].values()),'injection'):
                        c['text'] = {}
            return docs
        if route == '/api/scenarios':
            return json.loads((ai.ROOT/'tests/scenarios.json').read_text(encoding='utf-8'))
        if route == '/api/analytics':
            rows = store.history(owner)
            times = [r['ms'] for r in rows]
            with store.db() as db:
                fb = list(db.execute('SELECT participant,payload FROM feedback'))
            def group(key):
                return {v:sum(r[key]==v for r in rows) for v in sorted({r[key] for r in rows})}
            feedback = [json.loads(r['payload']) for r in fb]
            return {'total':len(rows),'categories':group('category'),'outcomes':group('outcome'),
                    'rules':group('rule'),'mean':round(statistics.mean(times)) if times else None,
                    'median':statistics.median(times) if times else None,
                    'demo_count':sum(r.get('evaluation',False) for r in rows),
                    'participants':len({r['participant'] for r in fb}),'feedback_count':len(feedback),
                    'satisfaction':round(statistics.mean(r['rating'] for r in feedback),2) if feedback else None,
                    'reports':course_report()}
        if route in ('/api/queue','/api/export'):
            if role != 'curator':
                raise PermissionError
            with store.db() as db:
                if route == '/api/export':
                    output = io.StringIO()
                    writer = csv.DictWriter(output,fieldnames=FIELDS)
                    writer.writeheader()
                    for row in db.execute('SELECT payload FROM feedback ORDER BY id'):
                        values = json.loads(row[0])
                        writer.writerow({k:("'" + v if isinstance(v,str) and v.lstrip()[:1] in ('=','+','-','@') else v)
                                         for k,v in values.items()})
                    return output.getvalue()
                rows = list(db.execute("SELECT r.payload,t.created FROM requests r LEFT JOIN tickets t ON t.id=r.id "
                                       "WHERE r.state='pending' OR t.id IS NOT NULL ORDER BY r.rowid DESC"))
            return sorted([dict(store.display(json.loads(r[0]),role), delivered_at=r[1]) for r in rows],
                          key=lambda r:(r['priority'],not r['urgent']))
        raise KeyError

    def post(self,route,data,owner,role):
        app = self.server
        if route == '/api/ask':
            form = {key:clean(data,key,limit,key=='question') for key,limit in
                    [('question',650),('context',420),('deadline',10),('request_id',32)]}
            if form['deadline']:
                dt.date.fromisoformat(form['deadline'])
            form.update(language=pick(data,'language',('ru','zh','en'),'ru'),
                        department=pick(data,'department',('','operations','hr','finance','it')),
                        category=pick(data,'category',('',)+CATEGORIES),
                        attachment=data.get('attachment') is True,urgent=data.get('urgent') is True)
            return app.flow.submit(owner,role,form,evaluation=data.get('demo') is True)
        if route == '/api/action':
            comment = clean(data,'comment',600)
            if hit(comment,'private'):
                raise ValueError
            return app.flow.action(clean(data,'id',32,True),owner,role,
                                   pick(data,'action',('lawyer','error','retry','close','close_ticket')),comment)
        if route == '/api/feedback':
            item = {k:clean(data,k,600,k in ('participant','task'))
                    for k in ('participant','task','comments','problems','suggestions')}
            if not re.fullmatch(r'[A-Za-z0-9_-]{3,24}',item['participant']) or any(hit(v,'private') for v in item.values()):
                raise ValueError
            if type(data.get('completed')) is not bool or any(type(data.get(k)) is not int or
                    not 1 <= data[k] <= 5 for k in ('ease','rating')):
                raise ValueError
            item.update(date=today(),completed=data['completed'],ease=data['ease'],rating=data['rating'])
            with app.store.db() as db:
                db.execute('INSERT INTO feedback(participant,at,payload) VALUES(?,?,?)',(item['participant'].lower(),now(),jd(item)))
            return {'ok':True}
        if role != 'curator':
            raise PermissionError
        if route == '/api/faults':
            with app.flow.lock:
                for feature in ('model','queue'):
                    if data.get(feature) is True:
                        app.faults.add(feature)
                    else:
                        app.faults.discard(feature)
            return {'ok':True}
        if route == '/api/docs':
            with app.flow.lock:
                return self.update_doc(data)
        if route == '/api/index':
            with app.flow.lock:
                return {'indexed':len(retrieval.indexes(app.store,retrieval.fragments(app.store.docs(role))))}
        raise KeyError

    def update_doc(self,data):
        store = self.server.store
        action = pick(data,'action',('create','revise','review','publish','suspend','archive'))
        target = clean(data,'version',80,action!='create')
        documents = {d['version_id']:d for d in store.docs('curator',eligible=False)}
        old = documents[target] if target else None
        if action in ('create','revise'):
            strings = [clean(data,k,n,True) for k,n in [('title',140),('terms',180),('ru',400),('zh',400),('en',400)]]
            if hit(' '.join(strings),'private') or hit(' '.join(strings),'injection'):
                raise ValueError
            since = clean(data,'valid_from',10) or today()
            until = clean(data,'valid_to',10)
            review = clean(data,'next_review',10,True)
            for value in [since,review]+([until] if until else []):
                dt.date.fromisoformat(value)
            if (until and since>=until) or review<=since:
                raise ValueError
            d = make_doc(secrets.token_hex(5),pick(data,'category',CATEGORIES),
                         pick(data,'type',('procedure','template','faq')), *strings,
                         group=pick(data,'group',('employee','curator')),since=since,until=until,review=review,
                         locator=clean(data,'locator',60,True),parent=old['document_id'] if old else None)
        else:
            d = old
            allowed = {'draft':('review',),'review':('publish','archive'),'published':('suspend','archive'),
                       'suspended':('review','archive'),'archived':()}
            if action not in allowed[d['status']]:
                raise ValueError
            d['status'] = {'review':'review','publish':'published','suspend':'suspended','archive':'archived'}[action]
            if action == 'publish':
                if (d['next_review_at']<=today() or d['valid_to'] and d['valid_to']<=today()
                    or d['valid_from']>today()):
                    raise ValueError
                d.update(approved_by='demo-curator',approved_at=now(),reviewed_at=today())
                retrieval.indexes(store,retrieval.fragments([d]))
        with store.db() as db:
            if action == 'publish':
                for prior in documents.values():
                    if prior['document_id']==d['document_id'] and prior['status']=='published' and prior['version_id']!=d['version_id']:
                        prior['status']='archived'
                        store.save_doc(db,prior)
                        store.event(db,prior['version_id'],'curator','archive',{'index':ai.SETTINGS['embedding']})
            store.save_doc(db,d)
            store.event(db,d['version_id'],'curator',action,{'index':ai.SETTINGS['embedding']})
        return d

def create_server(port, store=None):
    server = ThreadingHTTPServer(('127.0.0.1',port),Handler)
    server.store = store or Store()
    server.faults = set()
    server.flow = Workflow(server.store,server.faults)
    return server

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8765)
    args = parser.parse_args()
    available = ai.status()
    if sys.version_info < (3,8):
        raise SystemExit('Python 3.8 or newer is required.')
    if not available['connected']:
        print('Ollama unreachable at http://127.0.0.1:11434. Safe routing remains available.',flush=True)
    for key in ('chat','embed'):
        if not available[key]:
            print('Ollama model unavailable:',ai.SETTINGS['model' if key=='chat' else 'embedding'],flush=True)
    with create_server(args.port) as server:
        print('Legal Helpdesk: http://127.0.0.1:%d' % args.port,flush=True)
        if available['embed']:
            try:
                count = retrieval.indexes(server.store,retrieval.fragments(server.store.docs('curator')))
                print('Vector index ready:',len(count),flush=True)
            except ai.AIError as exc:
                print('Vector indexing deferred:',str(exc),flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return

if __name__ == '__main__':
    main()
