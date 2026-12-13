import contextlib
import datetime as dt
import json
import sqlite3
import uuid

from .ai import ROOT, digest

CATEGORIES = tuple('C%02d' % i for i in range(1, 9))
GROUPS = {'employee': ('employee',), 'curator': ('employee', 'curator')}
SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY, category TEXT, group_id TEXT,
 status TEXT, since TEXT, until_date TEXT, next_review TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS vectors(chunk TEXT, model TEXT, hash TEXT, vector TEXT,
 PRIMARY KEY(chunk,model,hash));
CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, owner TEXT, state TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY REFERENCES requests(id), state TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, request_id TEXT, at TEXT, role TEXT,
 event TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS feedback(id INTEGER PRIMARY KEY, participant TEXT, at TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, owner TEXT, role TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')

def today():
    return dt.date.today().isoformat()

def jd(value):
    return json.dumps(value, ensure_ascii=False)

def make_doc(id_, cat, typ, title, terms, ru, zh, en, group='employee', status='draft',
             since=None, until='', review=None, locator='п. 2', conflict='', parent=None):
    dates = (since or today(), until, review or (dt.date.today() + dt.timedelta(days=365)).isoformat())
    return dict(document_id=parent or 'DEMO-' + id_, version_id='DEMO-' + id_ + '-V1',
                category_id=cat, doc_type=typ, title=title, owner_role='curator',
                source_uri='demo://local/' + id_, jurisdiction='RU', scope='demo_internal',
                status=status, valid_from=dates[0], valid_to=dates[1], next_review_at=dates[2],
                reviewed_at=today() if status == 'published' else '',
                approved_at=now() if status == 'published' else '',
                approved_by='demo-curator' if status == 'published' else '',
                access_groups=[group], conflict=conflict, terms=terms,
                content_hash=digest(jd([title, locator, terms, ru, zh, en])),
                chunks=[dict(chunk_id='DEMO-' + id_ + '-P1', locator=locator, hash=digest(ru),
                             text={'ru': ru, 'zh': zh, 'en': en})])

def seed():
    for row in json.loads((ROOT / 'knowledge_base/seed.json').read_text(encoding='utf-8')):
        key = row[0]
        yield make_doc(*row, status='published', since='2024-01-01',
                       until='2025-01-01' if key == 'legacy' else '',
                       group='curator' if key == 'restricted' else 'employee',
                       conflict='travel-routing' if key.startswith('travel-') else '')

class Store:
    def __init__(self, path=None):
        self.path = path or ROOT / 'data/helpdesk.sqlite3'
        with self.db() as db:
            db.executescript(SCHEMA)
            if not db.execute("SELECT 1 FROM settings WHERE key='seed'").fetchone():
                for doc in seed():
                    self.save_doc(db, doc)
                db.execute("INSERT INTO settings VALUES ('seed','1')")

    @contextlib.contextmanager
    def db(self):
        db = sqlite3.connect(str(self.path), timeout=15)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def save_doc(self, db, d):
        db.execute('INSERT OR REPLACE INTO documents VALUES(?,?,?,?,?,?,?,?)',
                   (d['version_id'], d['category_id'], d['access_groups'][0], d['status'],
                    d['valid_from'], d['valid_to'], d['next_review_at'], jd(d)))

    def docs(self, role, eligible=True, category=None):
        groups = GROUPS[role]
        sql = 'SELECT payload FROM documents WHERE group_id IN (%s)' % ','.join('?' for _ in groups)
        args = list(groups)
        if eligible:
            sql += " AND status='published' AND since<=? AND (until_date='' OR until_date>?) AND next_review>?"
            args += [today()] * 3
        if category:
            sql += ' AND category=?'
            args.append(category)
        with self.db() as db:
            rows = [json.loads(row[0]) for row in db.execute(sql, args)]
        return [d for d in rows if not eligible or
                (d['jurisdiction']=='RU' and d['scope']=='demo_internal' and
                 d['approved_by'] and d['approved_at'] and d['reviewed_at'] and d['content_hash'])]

    def event(self, db, id_, role, event, data):
        db.execute('INSERT INTO events(request_id,at,role,event,payload) VALUES(?,?,?,?,?)',
                   (id_, now(), role, event, jd(data)))

    def request(self, id_, owner=None):
        with self.db() as db:
            row = db.execute('SELECT owner,payload FROM requests WHERE id=?', (id_,)).fetchone()
        if row is None or (owner is not None and row['owner'] != owner):
            raise KeyError(id_)
        return json.loads(row['payload'])

    def history(self, owner):
        with self.db() as db:
            return [json.loads(r[0]) for r in db.execute(
                'SELECT payload FROM requests WHERE owner=? ORDER BY rowid DESC', (owner,))]

    def display(self, result, role):
        out = dict(result)
        allowed = {d['version_id'] for d in self.docs(role)}
        out['sources'] = [s for s in result['sources'] if s['version_id'] in allowed]
        if result['outcome'] == 'answer' and len(out['sources']) != len(result['sources']):
            out.update(answer=[], withdrawn=True)
        return out
