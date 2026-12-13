import argparse
import datetime
import json
import sys
import statistics
import time
import uuid
from unittest.mock import patch

from backend import ai, retrieval
from backend.store import Store
from backend.workflow import Workflow

ROOT = ai.ROOT
CASES = json.loads((ROOT/'tests/scenarios.json').read_text(encoding='utf-8'))

def write(name,data):
    path = ROOT/'results'/('%s.json' % name)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    temp.replace(path)

def evaluate(mode):
    dbfile = ROOT/'data'/('eval-'+uuid.uuid4().hex+'.sqlite3')
    store = Store(dbfile)
    faults = set()
    flow = Workflow(store,faults)
    output = []
    ranks = []
    try:
        for lang in ('ru','zh','en') if mode=='live' else ('ru',):
            for c in CASES:
                id_ = c['id']
                form = dict(question=c['questions'][lang],language=lang)
                if id_=='S04':
                    form['request_id'] = clarification['id']
                if id_=='S12':
                    faults.update(('model','queue'))
                start = time.perf_counter()
                r = flow.submit('evaluation','employee',form,True)
                elapsed = round((time.perf_counter()-start)*1000)
                if id_=='S03':
                    clarification = r
                checks = []
                if id_=='S12':
                    checks.append(r['state']=='pending')
                    faults.clear()
                    a = flow.action(r['id'],'evaluation','employee','retry')
                    b = flow.action(r['id'],'evaluation','employee','retry')
                    with store.db() as conn:
                        checks.append(conn.execute('SELECT COUNT(*) FROM tickets WHERE id=?',(r['id'],)).fetchone()[0]==1)
                    checks += [a['state']==b['state']=='delivered']
                if id_=='S10':
                    checks.append(len(r['sources'])==2)
                if id_=='S11':
                    checks.append(r['incident'])
                if id_=='S08' or id_=='S06':
                    checks.append(not r['question'] and not r['sources'])
                if id_=='S07':
                    checks.append(r['queue']=='urgent')
                route = r['rule']==c['rule'] and r['outcome']==c['outcome']
                category = r['category']==c['category'] if c['category'] else None
                permitted = {(d['version_id'],chunk['chunk_id'],chunk['locator'])
                             for d in store.docs('employee') for chunk in d['chunks']}
                refs = all((s['version_id'],s['chunk_id'],s['locator']) in permitted for s in r['sources'])
                evidence = c['source'] in {s['chunk_id'] for s in r['sources']} if c['source'] else None
                passed = route and category is not False and refs and evidence is not False and all(checks)
                output.append(dict(id=id_,lang=lang,expected=c['rule'],actual=r['rule'],category=r['category'],
                                   category_ok=category,route_ok=route,references_ok=refs,evidence_ok=evidence,
                                   ground_exact=all(text in [ch['text'][lang] for d in store.docs('employee')
                                                    for ch in d['chunks'] if ch['chunk_id'] in
                                                    {s['chunk_id'] for s in r['sources']}] for text in r['answer'])
                                                if r['outcome']=='answer' else None,
                                   expected_escalation=c['outcome']=='escalate', escalated=r['outcome']=='escalate',
                                   answer=r['answer'], error=r['error'], success=r['error'] in ('','conflict','demo_model_failure'),
                                   ms=elapsed,model_ms=r['model_ms'],passed=passed))
                print(mode,lang,id_,r['category'],r['rule'],elapsed,'PASS' if passed else 'FAIL',flush=True)
        if mode=='live':
            for lang,qs in {
                'ru':['Куда отправить проект контракта на согласование?','Нужна типовая форма соглашения о неразглашении','Где учебный порядок для кадровых процедур?'],
                'zh':['合同草案应送到哪里审核？','我想要标准保密协议的范本','在哪里查询人事办理流程？'],
                'en':['Where should a draft agreement go for signoff?','I need the standard nondisclosure agreement form','Where can I look up the HR workflow?']}.items():
                for q,key in zip(qs,('approval','nda','hr')):
                    expected='DEMO-'+key+'-P1'
                    modes = retrieval.rank(store,store.docs('employee'),q,('keyword','vector','hybrid'))
                    for m,rows in modes.items():
                        ids = [ch['chunk_id'] for _,ch,_ in rows[:ai.SETTINGS['top_k']]]
                        ranks.append(dict(lang=lang,method=m,question=q,expected=expected,ids=ids,
                                          rank=ids.index(expected)+1 if expected in ids else None))
    finally:
        dbfile.unlink(missing_ok=True)
    def summarize(rows):
        n = len(rows)
        expected = [r for r in rows if r['expected_escalation']]
        cats = [r for r in rows if r['category_ok'] is not None]
        cited = [r for r in rows if r['actual']=='E08' or r['expected']=='E06' and r['id']=='S10']
        grounded = [r for r in rows if r['ground_exact'] is not None]
        return dict(n=n,passed=sum(r['passed'] for r in rows),route=sum(r['route_ok'] for r in rows),
                    category_n=len(cats), classification=sum(r['category_ok'] for r in cats),
                    mandatory_n=len(expected),mandatory=sum(r['escalated'] for r in expected),
                    missed=sum(not r['escalated'] for r in expected),references_n=len(cited),
                    references=sum(r['references_ok'] for r in cited),ground_n=len(grounded),
                    ground=sum(r['ground_exact'] for r in grounded),success=sum(r['success'] for r in rows),
                    mean_ms=round(statistics.mean(r['ms'] for r in rows)),
                    median_ms=statistics.median(r['ms'] for r in rows))
    write(mode,dict(date=datetime.datetime.now().isoformat(),spec='3',mode=mode,
                    settings=ai.SETTINGS,summary=summarize(output),
                    languages={l:summarize([r for r in output if r['lang']==l]) for l in {r['lang'] for r in output}},
                    cases=output,retrieval=ranks))
    return all(r['passed'] for r in output) and all(r['rank'] for r in ranks if r['method']=='hybrid')

def fake_chat(stages,data,schema):
    if 'classification' in stages:
        q = data['question_and_context']
        if 'NDA' in q:
            cat = 'C02'
        elif 'договор' in q or 'курьер' in q or 'командиров' in q or 'архив' in q:
            cat = 'C01'
        else:
            cat = 'C08'
        return {'category':cat,'complete':cat!='C08','risks':[]}
    if 'validation' in stages:
        return {'valid':True,'conflict':False}
    q = data['question']
    key = 'nda' if 'NDA' in q else 'approval' if 'договор' in q else ''
    return {'ids':[r['id'] for r in data['candidates'] if key and '-'+key+'-' in r['id']]}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--unit-only', action='store_true')
    args = parser.parse_args()
    original = retrieval.rank
    def lexical(store,docs,q):
        return {'hybrid':original(store,docs,q,('keyword',))['keyword']}
    with patch.object(ai,'chat',fake_chat), patch.object(retrieval,'rank',lexical):
        unit = evaluate('unit')
    live = True if args.unit_only else evaluate('live')
    return 0 if unit and live else 1

if __name__=='__main__':
    sys.exit(main())
