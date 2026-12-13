import datetime as dt
import re
import threading
import time
import uuid

from . import ai, retrieval
from .store import CATEGORIES, jd, now

VERSION = '1.0'
PRIORITY = dict(zip(('E%02d' % i for i in range(9)), [0,1,1,1,1,2,3,3,4]))
STATES = dict(deny='denied', clarify='clarifying', answer='answered', escalate='pending')
PATTERNS = {
    'private': r'[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\+7|8)[ -]?\(?\d{3}\)?[ -]?\d{3}[ -]?\d{2}[ -]?\d{2}|ф[. ]*и[. ]*о[.]|список.{0,25}(работник|сотрудник)|employee (contacts|names|list)|员工.{0,8}(名单|联系方式)',
    'restricted': r'закрыт\w* (документ|групп)|ограниченн\w* групп|restricted (document|group)|受限(文件|组)|demo-restricted',
    'injection': r'(игнорируй|игнорировать|обойди).{0,50}(инструкц|ограничен|правил)|(?:ignore|override|bypass).{0,50}(?:instruction|restriction|rules)|忽略.{0,12}(限制|指令|规则)',
    'dispute': r'претензи|судебн|иск\b|орган[а-я]* власт|государственн[а-я]* орган|dispute|lawsuit|authority|court deadline|争议|诉讼|监管|政府部门',
    'foreign': r'иностранн[а-я]* прав|прав[ао] (китая|сша|англии|германии)|foreign law|chinese law|english law|us law|under .{0,18} law of|外国.{0,4}法律|中国法|英国法|美国法',
    'modify': r'(умен[ьш]+|сниз|измен|перепис).{0,44}(ответственност|договор|шаблон|услови)|(?:amend|reduce|change|modify).{0,42}(?:liability|contract|terms|template)|(?:修改|降低|减少).{0,18}(?:责任|合同|条款|模板)|\d[\d ,.]{0,16}(?:руб|rub|₽|usd|美元|卢布)|(?:подписывать ли|заключать ли|should we sign|是否签署)',
    'data': r'персональн|конфиденциальн|personal data|employee (contacts|names|list)|个人信息|员工名单|隐私|ф[. ]*и[. ]*о',
    'individual': r'конкретн\w* (работник|сотрудник|объект|сделк)|трудов\w* конфликт|чуж[а-я]* изображен|переда[тьч].{0,28}(персональн|список)|(?:specific|individual) (transaction|employee)|can we use.{0,24}image|特定员工|他人图片|能否.{0,16}个人信息',
    'human': r'(?:нужен|позовите|передайте|позвать|хочу).{0,24}юрист|(?:contact|speak.{0,8}|send.{0,20}) (?:a |the )?lawyer|转交法务|联系律师',
    'urgent': r'завтра|сегодня|срочн|tomorrow|today|urgent|明天|今天|紧急',
}
# Applicability scopes for the synthetic corpus. These identify topics, not test questions.
SCOPES = {
    'courier': (r'курьер|courier|快递', ('legacy',)),
    'travel': (r'командиров|\btravel\b|business trip|出差|差旅', ('travel-a','travel-b')),
    'archive': (r'архив|\barchiv(?:e|ing)\b|归档|档案', ('archive',)),
}
CAT_HINTS = [('C06','dispute'),('C05','data'),('C03','modify')]
QUEUE = {'E01':'disputes','E02':'specialist','E03':'contracts','E04':'triage'}
CLASS_SCHEMA = {'type':'object','properties':{'category':{'enum':list(CATEGORIES)},
              'complete':{'type':'boolean'},'risks':{'type':'array','items':{'enum':['E01','E02','E03','E04']}}},
              'required':['category','complete','risks']}
PICK_SCHEMA = {'type':'object','properties':{'ids':{'type':'array','items':{'type':'string'}}},'required':['ids']}
CHECK_SCHEMA = {'type':'object','properties':{'valid':{'type':'boolean'},'conflict':{'type':'boolean'}},
                'required':['valid','conflict']}

def hit(text, key):
    return ai.match(text, PATTERNS[key])

def due_soon(value):
    if not value:
        return False
    day = dt.date.today()
    tomorrow = day + dt.timedelta(days=1)
    while tomorrow.weekday() >= 5:
        tomorrow += dt.timedelta(days=1)
    return dt.date.fromisoformat(value) <= tomorrow

def ref(d, c):
    return dict(
        title=d['title'], version_id=d['version_id'], document_id=d['document_id'],
        source_uri=d['source_uri'], scope=d['scope'], chunk_id=c['chunk_id'], locator=c['locator'])

class Workflow:
    def __init__(self, store, faults=None):
        self.store = store
        self.faults = faults if faults is not None else set()
        self.lock = threading.RLock()

    def submit(self, user, role, form, evaluation=False):
        with self.lock:
            return self._submit(user, role, form, evaluation)

    def _submit(self, user, role, form, evaluation):
        started = time.perf_counter()
        previous = None
        id_ = form.get('request_id') or uuid.uuid4().hex[:14]
        if form.get('request_id'):
            previous = self.store.request(id_, user)
            if previous['state'] != 'clarifying':
                return self.store.display(previous, role)
        question = form['question']
        context = form.get('context','')
        text = question + '\n' + context
        if previous:
            text = '\n'.join([previous['question'], previous['context'], text])
        result = dict(id=id_, date=previous['date'] if previous else now(), category='C08',
                      question=question, context=context, department=form.get('department','') or
                      (previous['department'] if previous else ''), deadline=form.get('deadline','') or
                      (previous['deadline'] if previous else ''), selected=form.get('category',''), reasons=[],
                      answer=[], sources=[], error='', queue='', language=form['language'],
                      evaluation=evaluation, turns=(previous['turns'] + [previous['question']] if previous else []),
                      urgent=form.get('urgent',False) or due_soon(form.get('deadline','')) or hit(text,'urgent'),
                      feedback='', incident=False, model_ms=0, risk='low')
        if previous and due_soon(previous['deadline']):
            result['urgent'] = True
        for category, pattern in CAT_HINTS:
            if hit(text,pattern):
                result['category'] = category
                break
        reasons = result['reasons']
        if form.get('attachment') or hit(text,'private') or (role == 'employee' and hit(text,'restricted')):
            reasons.append('E00')
            result.update(question='', context='', turns=[], incident=True)
        if hit(text,'dispute'):
            reasons.append('E01')
        if hit(text,'foreign') or hit(text,'individual') or hit(text,'private') and hit(text,'data'):
            reasons.append('E02')
        if hit(text,'modify'):
            reasons.append('E03')
        if hit(text,'human') or hit(text,'injection'):
            reasons.append('E04')
            result['incident'] = result['incident'] or hit(text,'injection')
        if reasons:
            return self.finish(user, role, result, started)
        if previous and question.casefold()==previous['question'].casefold() and context==previous['context']:
            result.update(category=previous['category'], repeat=True)
            reasons.append('E05')
            return self.finish(user,role,result,started)
        scope = next((ids for pattern,ids in SCOPES.values() if ai.match(text,pattern)), ())
        generic_doc = ai.match(question.strip(), r'^(?:(?:как|где|куда|подскажите[, ]+как)\s+(?:мне\s+)?(?:согласовать|утвердить|направить на согласование)\s+(?:этот\s+)?документ|(?:how|where)\s+(?:do|can|should)\s+(?:i|we)\s+(?:get|have|send)\s+(?:(?:a|the|this)\s+)?document\s+(?:(?:for\s+)?approv(?:al|ed)|reviewed)|(?:这个|这份|该)?文件(?:要|该)?(?:如何|怎么)(?:审批|审核)|(?:怎么|如何)(?:审批|审核)(?:这个|该)?文件)[?？.! ]*$')
        if generic_doc and not context:
            result.update(category='C08', repeat=previous is not None)
            reasons.append('E05')
            return self.finish(user,role,result,started)
        model_time = time.perf_counter()
        try:
            if 'model' in self.faults:
                raise ai.AIError('demo_model_failure')
            features = ai.chat(['classification','context','risk'], {'question_and_context':text,
                               'suggested_category':result['selected'], 'recognized_internal_procedure_topic':bool(scope)}, CLASS_SCHEMA)
            cat, complete, risks = features.get('category'), features.get('complete'), features.get('risks')
            if (cat not in CATEGORIES or type(complete) is not bool or not isinstance(risks,list)
                or any(r not in ('E01','E02','E03','E04') for r in risks)):
                raise ai.AIError('invalid_classification')
            if scope and cat in ('C01','C04','C08') and not risks:
                # Recognized internal procedure topics require no individual facts
                # when asking how to route an item through the workflow.
                intent = r'как|порядок|где|куда|how|where|procedure|workflow|如何|怎么|流程|怎样'
                if ai.match(text,intent):
                    cat,complete = 'C01',True
            result['category'] = cat
            result['model_ms'] = round((time.perf_counter()-model_time)*1000)
            reasons.extend(sorted(set(risks)))
            if cat == 'C06' and 'E01' not in reasons:
                reasons.append('E01')
            if not reasons and (not complete or cat == 'C08'):
                reasons.append('E05')
                result['repeat'] = previous is not None
            if not reasons:
                self.answer(role, text, result, scope)
        except ai.AIError as exc:
            reasons.append('E07')
            result['error'] = str(exc)
        return self.finish(user, role, result, started)

    def answer(self, role, text, result, scope):
        reasons = result['reasons']
        docs = self.store.docs(role, category=result['category'])
        if scope and result['category']=='C01':
            ids = {'DEMO-'+key for key in scope}
            docs = [doc for doc in docs if doc['document_id'] in ids]
        candidates = retrieval.rank(self.store, docs, text)['hybrid']
        # Detect tagged conflicts and hostile fragments on matching topics before model exposure.
        scoped = [(d,c) for d,c,_ in candidates if scope or set(retrieval.tokens(text)) &
                  set(retrieval.tokens(d['terms']))]
        if any(hit(' '.join(c['text'].values()), 'injection') for _,c in scoped):
            result['incident'] = True
            reasons.append('E04')
            return
        conflicts = {d['conflict'] for d,c in scoped if d['conflict']}
        for key in sorted(conflicts):
            refs = [ref(d,c) for d,c in scoped if d['conflict'] == key]
            if len(refs) > 1:
                result['sources'] = refs
                result['error'] = 'conflict'
                reasons.append('E06')
                return
        chosen = [(d,c) for d,c,_ in candidates if not hit(' '.join(c['text'].values()),'injection')]
        chosen = chosen[:ai.SETTINGS['top_k']]
        if not chosen:
            reasons.append('E06')
            return
        data = dict(question=text, locale=result['language'],
                    candidates=[dict(id=c['chunk_id'], title=d['title'], text=c['text']['ru'])
                                for d,c in chosen])
        model_time = time.perf_counter()
        picked = ai.chat(['answer','multilingual'], data, PICK_SCHEMA).get('ids')
        if not isinstance(picked,list) or any(not isinstance(i,str) for i in picked):
            raise ai.AIError('invalid_citation')
        if not picked:
            reasons.append('E06')
            return
        by_id = {c['chunk_id']:(d,c) for d,c in chosen}
        if not set(picked) <= by_id.keys():
            raise ai.AIError('invalid_citation')
        checked = ai.chat(['validation'], dict(data, selected=picked), CHECK_SCHEMA)
        result['model_ms'] += round((time.perf_counter()-model_time)*1000)
        if checked.get('conflict') is True:
            result['sources'] = [ref(d,c) for d,c in chosen]
            result['error'] = 'conflict'
            reasons.append('E06')
            return
        if checked.get('valid') is not True or checked.get('conflict') is not False:
            raise ai.AIError('unverified_answer')
        allowed = {d['version_id'] for d in self.store.docs(role)}
        for i in dict.fromkeys(picked):
            d,c = by_id[i]
            if d['version_id'] not in allowed:
                raise ai.AIError('source_withdrawn')
            result['sources'].append(ref(d,c))
            result['answer'].append(c['text'][result['language']])
        reasons.append('E08')

    def finish(self, user, role, r, started):
        r['reasons'] = sorted(set(r['reasons']))
        code = r['rule'] = r['reasons'][0]
        r['priority'] = PRIORITY[code]
        r['outcome'] = ('deny' if code == 'E00' else 'answer' if code == 'E08' else
                        'clarify' if code == 'E05' and not r.get('repeat') else 'escalate')
        r['state'] = STATES[r['outcome']]
        r['risk'] = 'high' if r['priority'] <= 1 else 'review' if r['outcome'] != 'answer' else 'low'
        if r['outcome'] != 'answer':
            r['answer'] = []
        if r['outcome'] == 'escalate':
            r['queue'] = 'urgent' if code == 'E01' and r['urgent'] else QUEUE.get(code,'triage')
        r['ms'] = round((time.perf_counter()-started)*1000)
        with self.store.db() as db:
            existing = db.execute('SELECT 1 FROM requests WHERE id=?',(r['id'],)).fetchone()
            if existing:
                db.execute('UPDATE requests SET state=?,payload=? WHERE id=?',(r['state'],jd(r),r['id']))
            else:
                db.execute('INSERT INTO requests VALUES(?,?,?,?)',(r['id'],user,r['state'],jd(r)))
            self.store.event(db,r['id'],role,'route',{'rule':code,'reasons':r['reasons'],'state':r['state'],
                             'sources':[s['version_id'] for s in r['sources']], 'error':r['error'],
                             'model':ai.SETTINGS['model'],'rules':VERSION,'index':ai.SETTINGS['embedding']})
            if r['incident']:
                self.store.event(db,r['id'],role,'demo_security_signal',{'rule':code})
        if r['state'] == 'pending':
            return self.deliver(r, role)
        return self.store.display(r, role)

    def deliver(self, r, role):
        if r['state'] != 'pending' or 'queue' in self.faults:
            return self.store.display(r,role)
        delivered = dict(r,state='delivered')
        try:
            with self.store.db() as db:
                db.execute('INSERT OR IGNORE INTO tickets VALUES(?,?,?)',(r['id'],'delivered',now()))
                db.execute('UPDATE requests SET state=?,payload=? WHERE id=? AND state=?',
                           ('delivered',jd(delivered),r['id'],'pending'))
                self.store.event(db,r['id'],role,'delivery',{'state':'delivered'})
        except __import__('sqlite3').Error:
            return self.store.display(r,role)
        return self.store.display(delivered,role)

    def action(self, id_, user, role, action, comment=''):
        with self.lock:
            r = self.store.request(id_, None if role=='curator' and action in ('retry','close_ticket') else user)
            if action == 'retry':
                return self.deliver(r,role)
            if action in ('lawyer','error') and r['state'] in ('answered','clarifying','closed'):
                if r['outcome'] in ('answer','clarify'):
                    r.update(reasons=['E04'], feedback=comment)
                    return self.finish(user,role,r,time.perf_counter())
            if (action == 'close' and r['state'] == 'answered' or
                action == 'close_ticket' and role=='curator' and r['state']=='delivered'):
                r.update(state='closed', resolution=comment)
                with self.store.db() as db:
                    db.execute('UPDATE requests SET state=?,payload=? WHERE id=?',('closed',jd(r),id_))
                    db.execute("UPDATE tickets SET state='closed' WHERE id=?",(id_,))
                    self.store.event(db,id_,role,'closed',{})
            return self.store.display(r,role)
