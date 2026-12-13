'use strict';
const $ = id => document.getElementById(id);
const main = $('main');
const languages = ['ru','zh','en'];
let lang = languages.includes(localStorage.getItem('legal-language')) ? localStorage.getItem('legal-language') : 'ru';
let role = 'employee', view = 'assistant', cases = [], conversation = [], busy = false;
let demoActive = false;
let draft = {}, noticeTimer, sourceTarget = '', generation = 0, editing = null;
const pages = ['assistant','history','knowledge','queue','analytics','settings'];
const cats = Array.from({length:8},(_,i)=>'C0'+(i+1));
const t = key => dictionary[key]?.[languages.indexOf(lang)] ?? key;
const category = c => c+' · '+t(c);
const errorLabel = key => t(dictionary[key] ? key : 'server_error');
function el(tag,text,cls){
  const node = document.createElement(tag);
  if(text !== undefined && text !== null) node.textContent = text;
  if(cls) node.className = cls;
  return node;
}
function append(parent,...children){parent.append(...children.filter(Boolean));return parent;}
function panel(title){return append(el('section',null,'card'),title?el('h2',title):null);}
function description(text){return el('p',text,'muted');}
function notify(message){
  $('notice').textContent = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(()=>$('notice').textContent='',5000);
}
async function api(path,body){
  const options = body===undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json','X-Legal-Desk':'1'},body:JSON.stringify(body)};
  const r = await fetch('/api/'+path,options);
  const data = await r.json();
  if(!r.ok) throw new Error(data.error || 'server_error');
  return data;
}
function act(fn){
  return async ev=>{
    const node=ev?.currentTarget;
    if(node) node.disabled=true;
    try { await fn(ev); } catch(e){notify(errorLabel(e.message));}
    finally{if(node)node.disabled=false;}
  };
}
function button(label,fn,cls){
  const b=el('button',t(label),cls);
  b.type='button';
  b.addEventListener('click',act(fn));
  return b;
}
function select(values,value,formatter=t){
  const node=el('select');
  values.forEach(v=>{const o=el('option',formatter(v));o.value=v;node.append(o);});
  node.value=value ?? '';
  return node;
}
function field(label, node){return append(el('label',null,node.type==='checkbox'?'check':''),node.type==='checkbox'?node:el('span',t(label)),node.type==='checkbox'?el('span',t(label)):node);}
function input(type='text',value='',required=false,max){
  const node=el(type==='textarea'?'textarea':'input');
  if(type!=='textarea')node.type=type;
  if(type==='checkbox') node.checked=Boolean(value); else node.value=value;
  node.required=required;
  if(max)node.maxLength=max;
  return node;
}
function pill(value){return el('span',t(value),'pill '+value);}
function stamp(value){return value?new Date(value).toLocaleString(lang):'—';}
function empty(){return description(t('empty'));}
function table(headers,rows){
  if(!rows.length)return empty();
  const tab=el('table');const head=el('tr');
  headers.forEach(k=>{const th=el('th',t(k));th.scope='col';head.append(th);});
  tab.append(append(el('thead'),head));
  const body=el('tbody');
  rows.forEach(row=>{const tr=el('tr');row.forEach(v=>tr.append(v instanceof Node?append(el('td'),v):el('td',v??'—')));body.append(tr);});
  tab.append(body);return append(el('div',null,'results'),tab);
}
function meta(data){
  const node=el('dl');
  Object.entries(data).forEach(([k,v])=>node.append(el('dt',t(k)),el('dd',v??'—')));
  return node;
}
function details(label,content){
  return append(el('details'),el('summary',label),content);
}
function header(){
  document.documentElement.lang=lang==='zh'?'zh-CN':lang;
  $('demo').textContent=t('demo');$('workspace').textContent=t('workspace');
  $('local').textContent=t('local');$('jurisdiction').textContent=t('jurisdiction');
  $('lang').value=lang;
  $('role').replaceChildren(...select(['employee','curator'],role).options);
  $('role').value=role;$('role').setAttribute('aria-label',t('employee')+' / '+t('curator'));
  $('nav').replaceChildren(...pages.map(p=>{
    const b=button(p,()=>navigate(p));if(p===view)b.setAttribute('aria-current','page');return b;
  }));
}
async function navigate(page){
  view=page;await render();
}
async function render(){
  const stamp=++generation;
  header();
  const base=append(el('section'),el('h1',t(view)));
  main.replaceChildren(base);
  const screen={assistant,history,knowledge,queue,analytics,settings}[view];
  try {await screen(base);}
  catch(e){if(stamp===generation)base.append(el('p',errorLabel(e.message),'notice'));}
}
function showSources(r){
  const box=el('div');
  if(!r.sources.length)return box;
  box.append(el('h3',t('sources')));
  for(const s of r.sources){
    const link=button('details',()=>{sourceTarget=s.version_id;return navigate('knowledge');});
    box.append(append(el('div',null,'source'),el('strong',s.title),el('p',s.version_id+' · '+s.locator),link));
  }
  return box;
}
function showRequest(r, page){
  const box=el('div');
  const tags=append(el('div',null,'tags'),pill(r.outcome),pill(r.state),el('span',category(r.category)),
                    el('span',t('risk')+' · '+t(r.risk==='review'?'reviewRisk':r.risk)));
  box.append(tags);
  if(page!=='assistant' && r.question)box.append(el('p',r.question));
  if(page!=='assistant' && r.context)box.append(el('p',t('context')+' · '+r.context));
  if(r.turns?.length)box.append(details(t('history'),el('p',r.turns.join('\n'))));
  if(r.outcome==='answer') {
    box.append(...r.answer.map(p=>el('p',p)),description(t(r.withdrawn?'withdrawn':'answerHelp')));
  }
  if(r.state==='clarifying')box.append(el('p',t('clarifyHelp')));
  if(r.outcome==='deny')box.append(el('p',t('denyHelp')));
  if(r.state==='pending')box.append(el('p',t('pendingHelp')));
  if(r.state==='delivered')box.append(description(t('noRealLawyer')));
  box.append(el('p',(r.reasons||[]).map(code=>code+' · '+t(code)).join(' / ')));
  if(r.error==='conflict')box.append(description(t('conflict')));
  if(r.error && r.error!=='conflict')box.append(description(errorLabel(r.error)));
  if(r.queue)box.append(description(t('queue')+' · '+t(r.queue)+' · '+t('priority')+' '+r.priority));
  if(r.deadline)box.append(description(t('deadline')+' · '+r.deadline));
  if(r.feedback)box.append(el('p',t('comments')+' · '+r.feedback));
  if(r.resolution)box.append(el('p',t('resolution')+' · '+r.resolution));
  box.append(showSources(r),description(r.id+' · '+t('time')+' '+r.ms+' · '+t('modelTime')+' '+r.model_ms));
  const actions=el('div',null,'actions');
  const comment=input('text','',false,600);
  function action(key,label,withComment=false){
    actions.append(button(label,async ()=>{
      const next=await api('action',{id:r.id,action:key,comment:withComment?comment.value:''});
      conversation=conversation.map(item=>item.id===next.id?next:item);
      await render();
    }));
  }
  if(r.state==='pending')action('retry','retry');
  if(page==='queue' && r.state==='delivered'){
    box.append(field('resolution',comment));action('close_ticket','closeTicket',true);
  } else if(page!=='queue' && ['answered','clarifying'].includes(r.state)){
    box.append(field('comments',comment));
    action('lawyer','lawyer',true);action('error','errorAction',true);
    if(r.state==='answered')action('close','close');
  }
  return append(box,actions);
}
async function assistant(base){
  base.append(description(t('assistantDesc')));
  const chat=panel(), side=panel(t('examples'));
  const list=el('div',null,'conversation');list.setAttribute('aria-live','polite');
  if(!conversation.length)list.append(description(t('waiting')));
  for(const r of conversation){
    if(r.question)list.append(el('div',r.question,'bubble user'));
    list.append(append(el('div',null,'bubble result'),showRequest(r,'assistant')));
  }
  if(busy)list.append(append(el('p',null,'notice'),el('span',null,'loader'),el('span',t('loading'))));
  const form=el('form');
  const question=input('textarea',draft.question,true,650), context=input('textarea',draft.context,false,420);
  const dept=select(['','operations','hr','finance','it'],draft.department,v=>v?t(v):'—');
  const cat=select(['',...cats],draft.category,v=>v?category(v):t('auto'));
  const date=input('date',draft.deadline), urgent=input('checkbox',draft.urgent), attachment=input('checkbox',draft.attachment);
  const data=()=>({question:question.value,context:context.value,department:dept.value,
                          category:cat.value,deadline:date.value,urgent:urgent.checked,attachment:attachment.checked});
  form.addEventListener('input',()=>draft=data());
  const go=el('button',t('send'),'primary');go.disabled=busy;
  const reset=button('new',()=>{conversation=[];draft={};demoActive=false;return render();});reset.disabled=busy;
  const last = conversation[conversation.length-1];
  append(form,field('question',question),details(t('context'),append(el('div'),
         field('context',context),append(el('div',null,'fields'),field('department',dept),field('suggested',cat),field('deadline',date)),
         append(el('div',null,'row'),field('urgency',urgent),field('attachment',attachment)))),
         append(el('div',null,'actions'),go,reset));
  if(last?.state==='clarifying') form.querySelector('details').open=true;
  form.onsubmit=async e=>{
    e.preventDefault();if(busy)return;
    const payload={...data(),language:lang,demo:demoActive,request_id:last?.state==='clarifying'?last.id:''};
    busy=true;draft=data();await render();
    try{
      const r=await api('ask',payload);
      conversation.push(r);draft={department:dept.value};
    }catch(err){notify(errorLabel(err.message));}
    finally{busy=false;await render();}
  };
  append(chat,list,form);
  side.append(description(t('synthetic')));
  const demo=select(cases.map(c=>c.id),cases[0]?.id,id=>id+' · '+t(id));
  const chosen=el('p');
  const update=()=>{const c=cases.find(x=>x.id===demo.value);chosen.textContent=c?c.rule+' · '+t(c.outcome)+(c.id==='S04'?' '+t('s04help'):c.id==='S12'?' '+t('s12help'):''):'';};
  demo.addEventListener('change',update);update();
  const use=button('run',()=>{
    const c=cases.find(x=>x.id===demo.value);
    if(!c)return;
    if(c.id!=='S04' && last?.state==='clarifying')conversation=[];
    demoActive=true;
    draft={question:c.questions[lang],attachment:c.id==='S06'};return render();
  });
  append(side,field('task',demo),chosen,use);
  base.append(append(el('div',null,'grid'),chat,side));
  if(conversation.length>1||busy)list.scrollTop=list.scrollHeight;
}
async function history(base){
  const rows=await api('history'), box=panel();
  const q=input(), cat=select(['',...cats],'',v=>v?category(v):t('all'));
  const outcome=select(['','answer','clarify','escalate','deny'],'',v=>v?t(v):t('all'));
  const results=el('div');
  const show=()=>{
    const term=q.value.toLocaleLowerCase();
    const selected=rows.filter(r=>(!cat.value||cat.value===r.category)&&(!outcome.value||outcome.value===r.outcome)&&
                                 [r.id,r.question,r.context].some(v=>v.toLocaleLowerCase().includes(term)));
    results.replaceChildren(table(['id','date','category','outcome','time','details'],selected.map(r=>[
      r.id,stamp(r.date),category(r.category),pill(r.outcome),r.ms,details(t('details'),showRequest(r,'history'))
    ])));
  };
  [q,cat,outcome].forEach(f=>f.addEventListener('input',show));show();
  base.append(append(box,append(el('div',null,'fields'),field('search',q),field('category',cat),field('outcome',outcome)),results));
}
async function knowledge(base){
  const docs=await api('docs'), box=panel();
  const q=input(), cat=select(['',...cats],'',v=>v?category(v):t('all')), results=el('div');
  function documentDetails(d){
    const node=append(el('div'),meta({id:d.document_id,version:d.version_id,type:t(d.doc_type),group:d.access_groups.map(t).join(', '),
                                     valid_from:d.valid_from,valid_to:d.valid_to||'—',next_review:d.next_review_at,
                                     sources:d.source_uri,jurisdiction:t('jurisdiction')}));
    d.chunks.forEach(c=>node.append(el('p',c.locator+' · '+c.chunk_id),pill(c.embedding_ref?'indexed':'notIndexed'),
      el('p',c.text[lang] || c.text.ru || '')));
    if(role==='curator'){
      const actions=el('div',null,'actions');
      const byState={draft:['review'],review:['publish','archive'],published:['suspend','archive'],suspended:['review','archive'],archived:[]};
      byState[d.status].forEach(a=>actions.append(button(a==='review'?'reviewAction':a,async()=>{
        await api('docs',{version:d.version_id,action:a});notify(t('ok'));await render();
      })));
      actions.append(button('revise',()=>{editing=d;return render();}));node.append(actions);
    }
    const det=details(t('details'),node);
    if(sourceTarget===d.version_id)det.open=true;
    return det;
  }
  const show=()=>{
    const term=q.value.toLocaleLowerCase();
    const selected=docs.filter(d=>(!cat.value||cat.value===d.category_id) &&
      [d.title,d.terms,d.version_id,...d.chunks.flatMap(c=>Object.values(c.text))].some(v=>v.toLocaleLowerCase().includes(term)));
    results.replaceChildren(table(['title','category','state','version','details'],selected.map(d=>[
      d.title,category(d.category_id),pill(d.status),d.version_id,documentDetails(d)
    ])));
  };
  [q,cat].forEach(f=>f.addEventListener('input',show));show();
  base.append(description(t('kbHelp')),append(box,append(el('div',null,'fields'),field('search',q),field('category',cat)),results));
  if(role==='curator'){
    const old=editing, form=el('form'), d=old?.chunks[0];
    const values={title:input('text',old?.title,true,140),terms:input('text',old?.terms,true,180),
      category:select(cats,old?.category_id||'C01',category),type:select(['procedure','template','faq'],old?.doc_type||'procedure'),
      group:select(['employee','curator'],old?.access_groups[0]||'employee'),locator:input('text',d?.locator||'п. 2',true,60),
      valid_from:input('date',old?.valid_from),valid_to:input('date',old?.valid_to),next_review:input('date',old?.next_review_at,true),
      ru:input('textarea',d?.text.ru,true,400),zh:input('textarea',d?.text.zh,true,400),en:input('textarea',d?.text.en,true,400)};
    const inputs=el('div',null,'fields');
    Object.entries(values).forEach(([k,v])=>inputs.append(field(languages.includes(k)?k.toUpperCase():k,v)));
    const save=el('button',t('save'),'primary');append(form,inputs,save);
    form.onsubmit=e=>{e.preventDefault();act(async()=>{save.disabled=true;try{
      await api('docs',{...Object.fromEntries(Object.entries(values).map(([k,v])=>[k,v.value])),
        action:old?'revise':'create',version:old?.version_id||''});
      editing=null;notify(t('ok'));await render();
    }finally{save.disabled=false;}})();};
    base.append(append(panel(t(old?'revise':'create')),form,old?button('create',()=>{editing=null;return render();}):null));
  }
}
async function queue(base){
  base.append(description(t('queueHelp')));
  if(role!=='curator'){base.append(append(panel(),description(t('curatorOnly'))));return;}
  const list=await api('queue');
  const box=panel(), filter=select(['','pending','delivered','closed'],'',v=>v?t(v):t('all'));
  const results=el('div');
  const show=()=>results.replaceChildren(table(['id','date','category','reason','priority','queue','state','details'],
    list.filter(r=>!filter.value||r.state===filter.value).map(r=>[r.id,stamp(r.date),category(r.category),
      r.rule+' · '+t(r.rule),r.priority,t(r.queue),pill(r.state),details(t('details'),showRequest(r,'queue'))])));
  filter.onchange=show;show();base.append(append(box,field('state',filter),results));
}
function bars(title,distribution){
  const box=panel(t(title)), max=Math.max(1,...Object.values(distribution));
  for(const [k,n] of Object.entries(distribution)){
    const m=el('meter');m.min=0;m.max=max;m.value=n;m.setAttribute('aria-label',t(k));
    box.append(append(el('div',null,'bar'),el('span',t(k)),m,el('strong',n)));
  }
  if(!Object.keys(distribution).length)box.append(empty());
  return box;
}
function testTable(report){
  const ratio=(a,b)=>b ? a+'/'+b : '—';
  return table(['language','passed','classification','routing','recall','missed','references','ground','success','mean','median'],
    Object.entries({...report.languages,all:report.summary}).map(([l,r])=>[l==='all'?t(l):l.toUpperCase(),
      ratio(r.passed,r.n),ratio(r.classification,r.category_n),ratio(r.route,r.n),ratio(r.mandatory,r.mandatory_n),
      r.missed,ratio(r.references,r.references_n),ratio(r.ground,r.ground_n),ratio(r.success,r.n),r.mean_ms,r.median_ms]));
}
async function analytics(base){
  const a=await api('analytics');
  base.append(description(t('analyticsHelp')));
  const metrics=el('div',null,'metrics');
  Object.entries({total:a.total,mean:a.mean,median:a.median,participants:a.participants,
                  demo_count:a.demo_count,feedback:a.feedback_count,satisfaction:a.satisfaction})
    .forEach(([k,v])=>metrics.append(append(el('section',null,'card metric'),el('strong',v??'—'),el('span',t(k)))));
  base.append(metrics,append(el('div',null,'metrics'),bars('category',a.categories),bars('outcome',a.outcomes),bars('reason',a.rules)));
  const tests=panel(t('tests'));
  for(const key of ['unit','live']){
    const report=a.reports[key];
    tests.append(el('h3',t(key)),report?testTable(report):empty());
  }
  for(const key of ['http','browser']) if(a.reports[key]?.checks){
    const checks=a.reports[key].checks;
    tests.append(el('h3',t(key)),description(checks.filter(c=>c.passed).length+'/'+checks.length+' ? '+t('passed')));
  }
  if(a.reports.live?.retrieval?.length){
    const rows=[];
    for(const l of languages)for(const method of ['keyword','vector','hybrid']){
      const run=a.reports.live.retrieval.filter(r=>r.lang===l&&r.method===method);
      rows.push([l.toUpperCase(),t(method),run.filter(r=>r.rank).length+'/'+run.length,
                 (run.reduce((s,r)=>s+(r.rank?1/r.rank:0),0)/run.length).toFixed(3)]);
    }
    tests.append(el('h3',t('retrieval')),table(['language','retrieval','Hit@K','MRR@K'],rows));
  }
  base.append(tests);
  const f=el('form'), fields=el('div',null,'fields'), controls={participant:input('text','',true,24),
    task:input('text','',true,100),completed:input('checkbox'),ease:select(['1','2','3','4','5'],'3'),
    rating:select(['1','2','3','4','5'],'3'),comments:input('textarea','',false,600),
    problems:input('textarea','',false,600),suggestions:input('textarea','',false,600)};
  controls.participant.pattern='[A-Za-z0-9_-]{3,24}';
  Object.entries(controls).forEach(([k,v])=>fields.append(field(k,v)));
  const save=el('button',t('save'),'primary');append(f,fields,save);
  f.onsubmit=e=>{e.preventDefault();act(async()=>{save.disabled=true;try{
    await api('feedback',Object.fromEntries(Object.entries(controls).map(([k,v])=>[k,
      v.type==='checkbox'?v.checked:['ease','rating'].includes(k)?Number(v.value):v.value])));
    notify(t('ok'));await render();
  }finally{save.disabled=false;}})();};
  const box=append(panel(t('feedback')),description(t('synthetic')),f);
  if(role==='curator'){const a=el('a',t('export'),'button');a.href='/api/export';a.download='feedback.csv';box.append(append(el('div',null,'actions'),a));}
  base.append(box);
}
async function settings(base){
  const s=await api('status');
  const box=append(panel(t('config')),meta({ollama:t(s.connected?'online':'offline'),
    chat:s.settings.model+' · '+t(s.chat?'online':'offline'),embed:s.settings.embedding+' · '+t(s.embed?'online':'offline'),
    cap:s.settings.context,temp:s.settings.temperature,'Top-K':s.settings.top_k,indexWeight:s.settings.weight,
    index:s.indexed,versionApp:s.version,local:t('yes')}),description(t('settingsHelp')));
  if(role==='curator'){
    const model=input('checkbox',s.faults.includes('model')), queue=input('checkbox',s.faults.includes('queue'));
    base.append(box,append(panel(t('faults')),field('faultModel',model),field('faultQueue',queue),
      button('save',async()=>{await api('faults',{model:model.checked,queue:queue.checked});notify(t('ok'));}),
      button('reindex',async()=>{await api('index',{});notify(t('ok'));await render();})));
  }else base.append(box);
}
$('lang').onchange=()=>{lang=$('lang').value;localStorage.setItem('legal-language',lang);render();};
$('role').onchange=act(async()=>{role=(await api('session',{role:$('role').value})).role;editing=null;await render();});
(async()=>{
  try{role=(await api('session')).role;cases=await api('scenarios');await render();}
  catch(e){notify(errorLabel(e.message));}
})();
