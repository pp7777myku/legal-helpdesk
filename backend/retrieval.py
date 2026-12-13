"""Filtered lexical and semantic ranks over a small corpus, fused with RRF."""
import json
import math
import re
from collections import Counter
from . import ai

def tokens(text):
    words = re.findall(r'[a-z0-9]+|[а-яё]+|[\u3400-\u9fff]+', text.lower())
    result = []
    for word in words:
        if '\u3400' <= word[0] <= '\u9fff':
            result.extend(word[i:i+2] for i in range(len(word)-1))
        elif len(word) >= 3:
            result.append(word[:5] if 'а' <= word[0] <= 'я' and len(word)>5 else word)
    return result

def fragments(documents):
    return [(d, c, d['title'] + '\n' + c['text']['ru']) for d in documents for c in d['chunks']]

def indexes(store, rows):
    model_status = ai.status()
    if not model_status['embed']:
        raise ai.AIError('embedding_unavailable')
    key = ai.SETTINGS['embedding'] + '@' + str(model_status['digest'])
    vectors = {}
    missing = []
    with store.db() as db:
        for d, c, text in rows:
            hash_ = ai.digest(text)
            id_ = c['chunk_id']
            row = db.execute('SELECT vector FROM vectors WHERE chunk=? AND model=? AND hash=?',
                             (id_, key, hash_)).fetchone()
            if row:
                vectors[id_] = json.loads(row[0])
            else:
                missing.append((id_, hash_, text))
    for start in range(0, len(missing), 16):
        batch = missing[start:start+16]
        vals = ai.embed([x[2] for x in batch])
        with store.db() as db:
            for (id_, hash_, _), vec in zip(batch, vals):
                db.execute('INSERT OR REPLACE INTO vectors VALUES(?,?,?,?)',
                           (id_, key, hash_, json.dumps(vec, separators=(',', ':'))))
                vectors[id_] = vec
    return vectors

def keyword_scores(rows, query):
    corp = [Counter(tokens(d['terms'] + ' ' + ' '.join(c['text'].values()) + ' ' +
                           d['title'] + ' ' + d['version_id'])) for d,c,_ in rows]
    sums = [sum(doc.values()) for doc in corp]
    avg = (sum(sums) / len(corp) or 1) if corp else 1
    q = set(tokens(query))
    df = {t: sum(t in doc for doc in corp) for t in q}
    return [sum(math.log(1 + (len(corp)-df[t]+.5)/(df[t]+.5)) *
                (doc[t]*2.2)/(doc[t]+1.2*(.25+.75*size/avg))
                for t in q if doc[t]) for doc, size in zip(corp, sums)]

def rank(store, docs, query, methods=('hybrid',)):
    rows = fragments(docs)
    if not rows:
        return {m: [] for m in methods}
    kw = keyword_scores(rows, query)
    k = sorted((i for i,s in enumerate(kw) if s > 0), key=lambda i: -kw[i])
    if methods == ('keyword',):
        return {'keyword': [rows[i] for i in k]}
    vectors = indexes(store, rows)
    q = ai.embed([query])[0]
    scores = [sum(a*b for a,b in zip(q, vectors[c['chunk_id']])) for _,c,_ in rows]
    v = sorted((i for i,s in enumerate(scores) if s >= .28), key=lambda i: -scores[i])
    rrf = {}
    for ranking, weight in ((k, 1), (v, ai.SETTINGS['weight'])):
        if weight:
            for i, pos in enumerate(ranking, 1):
                rrf[pos] = rrf.get(pos, 0) + weight/(10+i)
    h = sorted(rrf, key=lambda i: -rrf[i])
    maps = {'keyword': k, 'vector': v, 'hybrid': h}
    return {m: [rows[i] for i in maps[m]] for m in methods}
