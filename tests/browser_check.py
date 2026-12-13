"""Optional GUI regression via installed Edge and preinstalled websocket-client."""
import base64
import datetime
import json
import os
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path

from backend import ai
from backend.server import create_server
from backend.store import Store
from tests.evaluate import write

def main():
    import websocket
    executable = Path(os.environ.get('ProgramFiles(x86)', 'C:/Program Files (x86)')) / 'Microsoft/Edge/Application/msedge.exe'
    profile = ai.ROOT / 'data/edge-test-profile'
    profile.mkdir(exist_ok=True)
    port_file = profile / 'DevToolsActivePort'
    if port_file.exists():
        port_file.unlink()
    db = ai.ROOT / 'data' / ('browser-'+uuid.uuid4().hex+'.sqlite3')
    checks = []
    with create_server(0,Store(db)) as server:
        url = 'http://127.0.0.1:%d' % server.server_port
        thread = threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        with (ai.ROOT/'results/edge.log').open('wb') as log:
            proc = subprocess.Popen([str(executable),'--headless=new','--no-sandbox','--disable-gpu','--in-process-gpu','--disable-features=RendererCodeIntegrity','--disable-gpu-shader-disk-cache','--disable-background-networking',
                                     '--disable-sync','--disable-component-update','--disable-extensions','--no-first-run',
                                     '--no-default-browser-check','--remote-debugging-port=0',
                                     '--user-data-dir='+str(profile),'--window-size=1440,1000',url],
                                    stdout=log,stderr=log)
            conn = None
            try:
                def until(fn,timeout=20):
                    finish = time.monotonic()+timeout
                    while time.monotonic()<finish:
                        if fn():
                            return
                        time.sleep(.25)
                    raise RuntimeError('Browser state did not arrive')
                until(port_file.exists)
                port = port_file.read_text().splitlines()[0]
                with urllib.request.urlopen('http://127.0.0.1:'+port+'/json/list',timeout=5) as response:
                    tabs=json.load(response)
                tab=next(t for t in tabs if t.get('type')=='page' and url in t.get('url',''))
                conn=websocket.create_connection(tab['webSocketDebuggerUrl'],timeout=15,suppress_origin=True)
                counter=0
                def cdp(method,params=None):
                    nonlocal counter
                    counter+=1
                    conn.send(json.dumps(dict(id=counter,method=method,params=params or {})))
                    while True:
                        packet=json.loads(conn.recv())
                        if packet.get('id')==counter:
                            if 'error' in packet:
                                raise RuntimeError(str(packet['error']))
                            return packet.get('result',{})
                def js(expr):
                    result=cdp('Runtime.evaluate',dict(expression=expr,returnByValue=True,awaitPromise=True))
                    if 'exceptionDetails' in result:
                        raise RuntimeError(result['exceptionDetails'].get('text'))
                    return result.get('result',{}).get('value')
                def check(label,condition,timeout=15):
                    try:
                        until(lambda:js(condition),timeout)
                    except Exception:
                        checks.append({'name':label,'passed':False})
                        raise
                    checks.append({'name':label,'passed':True})
                    print(label,'PASS',flush=True)
                check('assistant_default_ru',"document.documentElement.lang==='ru' && !!document.querySelector('textarea')")
                def switch(l):
                    js("document.querySelector('#lang').value="+json.dumps(l)+";document.querySelector('#lang').dispatchEvent(new Event('change'));")
                switch('zh')
                check('chinese_interface',"document.querySelector('h1').textContent.includes('法务')")
                switch('en')
                check('english_interface',"document.querySelector('h1').textContent==='AI legal assistant'")
                js("document.querySelector('.list, aside');[...document.querySelectorAll('button')].find(x=>x.textContent==='Use example').click()")
                check('demo_fills_question',"document.querySelector('textarea').value.includes('agreement')")
                js("document.querySelector('form').requestSubmit()")
                check('grounded_answer_in_browser',"document.querySelector('.bubble.result')?.textContent.includes('DEMO-approval-V1')",145)
                screenshot=cdp('Page.captureScreenshot',{'format':'png','captureBeyondViewport':False})
                (ai.ROOT/'results/assistant-en-local.png').write_bytes(base64.b64decode(screenshot['data']))
                def click(label):
                    js("[...document.querySelectorAll('button')].find(x=>x.textContent==="+json.dumps(label)+").click()")
                click('Request legal review')
                check('lawyer_delivery',"document.querySelector('.bubble.result')?.textContent.includes('Received by demo queue')")
                click('Lawyer queue')
                check('employee_queue_hidden',"document.querySelector('main').textContent.includes('Switch to the demo')")
                check('employee_api_denied',"(async()=> (await fetch('/api/queue')).status===403)()")
                js("document.querySelector('#role').value='curator';document.querySelector('#role').dispatchEvent(new Event('change'));")
                check('curator_queue_visible',"document.querySelector('main table')?.textContent.includes('Received by demo queue')")
                click('Knowledge base')
                check('curator_document_metadata',"document.querySelector('main table')?.textContent.includes('DEMO-nda-V1')")
                click('Analytics & testing')
                check('zero_human_participants',"[...document.querySelectorAll('.metric')].some(e=>e.textContent==='0Unique participants')")
                click('System settings')
                check('both_models_available',"document.querySelector('main').textContent.includes('bge-m3:latest · Available') && document.querySelector('main').textContent.includes('qwen3.5:9b · Available')")
                cdp('Emulation.setDeviceMetricsOverride',{'width':390,'height':844,'deviceScaleFactor':1,'mobile':True})
                click('AI legal assistant')
                check('mobile_width',"document.documentElement.scrollWidth<=390")
                switch('ru')
                check('russian_interface_restored',"document.querySelector('h1').textContent==='ИИ-помощник'")
            except Exception as exc:
                checks.append({'name':type(exc).__name__+': '+str(exc),'passed':False})
                print(str(exc))
            finally:
                if conn:
                    conn.close()
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                server.shutdown()
                thread.join()
    db.unlink(missing_ok=True)
    write('browser',dict(date=datetime.datetime.now().isoformat(),checks=checks))
    return int(not all(r['passed'] for r in checks))

if __name__=='__main__':
    raise SystemExit(main())
