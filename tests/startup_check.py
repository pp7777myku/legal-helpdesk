"""Check the already running start.bat instance without submitting requests."""
import datetime as dt
import http.cookiejar
import json
from urllib.request import HTTPCookieProcessor, ProxyHandler, build_opener

from tests.evaluate import write

endpoint = 'http://127.0.0.1:8765'
opener = build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()))
with opener.open(endpoint+'/',timeout=5) as page:
    html_ok = page.status==200 and b'Legal Helpdesk' in page.read()
with opener.open(endpoint+'/api/session',timeout=5) as response:
    role=json.load(response)['role']
with opener.open(endpoint+'/api/status',timeout=8) as response:
    status=json.load(response)
with opener.open(endpoint+'/api/analytics',timeout=8) as response:
    analytics=json.load(response)
record=dict(date=dt.datetime.now().isoformat(),url=endpoint,page_ok=html_ok,
            default_role=role,ollama=status['connected'],qwen=status['chat'],
            bge=status['embed'],indexed_chunks=status['indexed'],participants=analytics['participants'])
write('startup',record)
print(record)
raise SystemExit(0 if html_ok and role=='employee' and status['chat'] and status['embed'] else 1)
