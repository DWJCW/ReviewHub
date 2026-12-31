// Optional integration test. Use an isolated browser with a simulated microphone.
const { chromium } = require('playwright-core');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const assert = require('node:assert/strict');
const { createInterface } = require('node:readline');
const py = process.env.PYTHON || 'python3';
// Fully intercepted HTTPS origin. This test never contacts a model or a deployed site.
async function answerTest(browser) {
  const page = await browser.newPage({locale:'de-AT',viewport:{width:390,height:844}});
  page.setDefaultTimeout(8000);
  const errors = [], requests = [], polls = [];
  page.on('pageerror',err => errors.push(err.message));
  const now = new Date().toISOString();
  const info = {id:'sample',title:'测试问题',version:1,workspace:'research',open_count:3,updated_at:now};
  const question = {id:'q1',body:'如何核对？',status:'open',tag:'question',replies:[],created_at:now};
  const comments = [question,{...question,id:'q2',tag:'edit',body:'文档库',audio:{id:'voice1',size:1000},
    recordings:[{id:'voice1',size:1000},{id:'voice2',size:2000}]},{...question,id:'q3',status:'resolved'},
    {...question,id:'q4',replies:[{id:'r1',author:'agent',body:'已回答',created_at:now}]}];
  let previewCalls = 0;
  const job = n => String(n).padStart(32,'0');
  await page.route('**/*', async route => {
    const request = route.request(), url = new URL(request.url());
    const send = (json,status=200) => route.fulfill({json,status});
    const p = url.pathname;
    if (['/','/app.js','/i18n.js','/app.css'].includes(p))
      return route.fulfill({path:path.join(__dirname,'..','reviewhub','static',p==='/'?'index.html':p.slice(1))});
    if (p==='/api/docs') return send({documents:[info],remote:true,answers:true,voice_previews:true,workspaces:[{id:'research',name:'测试',doc_count:1,open_count:3}]});
    if (p==='/api/docs/sample/previews/1') return send({voice1:++previewCalls===1 ?
      {pending:true} : {text:'<b>ReviewHub</b> 中文语音 test '.repeat(18),seconds:65},voice2:{text:'second clip',seconds:12}});
    if (p==='/api/docs/sample') {
      const version = Number(url.searchParams.get('version') || 1);
      return send({...info,version,versions:[1,2],frame:'<p>测试</p>',comments:version===1 ? comments : []});
    }
    if (p==='/api/docs/sample/replies') {
      const reply = {id:'next',author:'user',body:request.postDataJSON().body,created_at:now};
      question.replies.push(reply);
      return send(reply);
    }
    if (p==='/api/docs/sample/answer') {
      requests.push(request.postDataJSON());
      const n = requests.length;
      return send({job_id:job(n),state:n===2?'failed':'pending',error:'生成失败，请重试。'});
    }
    if (p.startsWith('/api/answers/')) {
      const id = p.split('/').pop();
      polls.push(id);
      if (id===job(3)) return send({error:'任务已过期'},404);
      question.replies.push({id,author:'agent',body:'模拟回复',created_at:now});
      return send({state:'done',job_id:id});
    }
    return route.abort();
  });
  try {
    await page.goto('https://reviewhub.invalid/?doc=sample');
    await page.click('#toggle');
    const ask = page.locator('.aiAnswer');
    await ask.waitFor();
    assert.equal(await page.inputValue('#language'),'de');
    assert.equal(await ask.innerText(),'KI fragen');
    assert.equal(await page.locator('article[data-id=q2] p').innerText(),'文档库');
    const voice = page.locator('[data-voice=voice1]');
    await voice.locator('.voiceText').waitFor();
    assert.equal(await voice.locator('b').count(),0);
    assert.match(await page.locator('[data-clip=voice1]').innerText(),/1:05/);
    assert.match(await page.locator('[data-clip=voice2]').innerText(),/0:12/);
    assert.equal(await page.locator('[data-voice=voice2] .voiceText').innerText(),'second clip');
    const more = voice.locator('button');
    await more.click();
    assert.equal(await more.getAttribute('aria-expanded'),'true');
    await more.click();
    assert.equal(await more.getAttribute('aria-expanded'),'false');
    for (const lang of ['en','zh-CN','de']) {
      await page.selectOption('#language',lang);
      for (const width of [320,360,390]) {
        await page.setViewportSize({width,height:844});
        assert(await page.isVisible('#connection'));
        assert(await page.isVisible('#home b'));
        assert(await page.locator('header').evaluate(h=>h.scrollWidth<=h.clientWidth),lang+' header at '+width);
      }
    }
    await ask.click();
    assert.match(await page.locator('#answerDetails').innerText(),/OpenAI-Modell/);
    await page.click('#cancelAnswer');
    await page.selectOption('#language','zh-CN');
    assert.equal(await ask.count(),1);
    await ask.click();
    assert.match(await page.locator('#answerDetails').innerText(),/OpenAI/);
    await page.click('#cancelAnswer');
    assert.equal(requests.length,0);
    await ask.click();
    await page.click('#confirmAnswer');
    await page.locator('.aiAnswer:disabled').waitFor();
    await page.fill('#body','未提交批注');
    const thread = page.locator('article[data-id=q1]');
    await thread.getByRole('button',{name:'回复',exact:true}).click();
    const draft = thread.locator('textarea');
    await draft.fill('追问草稿');
    await thread.getByText('模拟回复').waitFor();
    assert.equal(await ask.count(),0);
    assert.equal(await draft.inputValue(),'追问草稿');
    assert.equal(await page.inputValue('#body'),'未提交批注');
    assert.equal(await draft.evaluate(e=>e===document.activeElement),true);
    await page.fill('#body','');
    await thread.getByRole('button',{name:'发送回复'}).click();
    await ask.click();
    await thread.getByText('生成失败，请重试。').waitFor();
    await ask.click();
    await thread.getByText(/回答任务已过期/).waitFor();
    await page.setViewportSize({width:1360,height:860});
    await ask.click();
    await page.locator('.aiAnswer:disabled').waitFor();
    await page.selectOption('#version','2');
    await page.locator('article').first().waitFor({state:'detached'});
    await page.waitForResponse(r=>r.url().endsWith('/answers/'+job(4)));
    assert.equal(await page.locator('.reply').count(),0);
    assert.deepEqual(polls,[job(1),job(3),job(4)]);
    assert.equal(new Set(requests.map(r=>r.request_id)).size,4);
    assert(requests.every(r=>r.workspace==='research' && r.version===1 && r.comment_id==='q1'));
    assert.deepEqual(errors,[]);
  } finally { await page.close(); }
}
async function workspaceTest(page, snap) {
  const choose = id => page.click('#workspaceList .workspaceItem[data-id="' + id + '"]');
  const save = async () => {
    await page.click('#workspaceSave');
    await page.locator('#workspaceDialog').waitFor({state:'hidden'});
  };
  await page.click('#home');
  await page.click('#newWorkspace');
  await page.fill('#workspaceName','研究笔记');
  await page.fill('#workspaceSlug','research');
  await save();
  assert.equal(new URL(page.url()).search,'?workspace=research');
  assert.equal(await page.locator('#documents .docRow').count(),0);
  await page.click('#renameWorkspace');
  await page.fill('#workspaceName','论文精读');
  await save();
  assert.equal(await page.locator('#libraryTitle').textContent(),'论文精读');
  await choose('');
  await page.click('.moveDoc[data-id="first-review"]');
  await page.selectOption('#moveTarget','research');
  await save();
  assert.equal(await page.locator('.docRow button').count(),0);
  await choose('default');
  assert.equal(await page.locator('.docRow').count(),1);
  await choose('research');
  await page.reload();
  await page.locator('.docRow[data-id="first-review"]').waitFor();
  assert.equal(await page.locator('.docRow').count(),1);
  await snap('workspace');
  await page.click('.docRow[data-id="first-review"]');
  await page.locator('main').waitFor();
  assert.equal(new URL(page.url()).search,'?doc=first-review');
  await page.reload();
  await page.selectOption('#version','1');
  await page.locator('.reply').waitFor();
  await page.click('#tocBtn');
  await page.getByText('research',{exact:true}).and(page.locator('.chapterSpace code')).waitFor();
  await page.click('#home b');
  await page.locator('#library').waitFor();
  assert.equal(new URL(page.url()).search,'?workspace=research');
  await page.goBack();
  await page.locator('main').waitFor();
  await page.goForward();
  await page.locator('#library').waitFor();
  await page.setViewportSize({width:390,height:844});
  await page.click('#workspaceToggle');
  const move = await page.locator('.moveDoc').boundingBox();
  const version = await page.locator('.docRow .latest').boundingBox();
  assert(version.y >= move.y + move.height, 'Version should sit below the Move action');
  await snap('mobile-workspaces');
  await page.selectOption('#language','de');
  assert.equal(await page.locator('#libraryTitle').innerText(),'论文精读');
  await snap('mobile-workspaces-de');
  await page.selectOption('#language','zh-CN');
  await choose('');
  assert.equal(await page.locator('.docRow').count(),2);
  assert(await page.evaluate(()=>document.querySelector('#library').scrollWidth<=innerWidth));
  await page.click('#workspaceToggle');
  await page.click('#newWorkspace');
  const longName = '多模态文档归档 · ' + 'LongWorkspace'.repeat(4);
  await page.fill('#workspaceName',longName);
  await save();
  assert(new URL(page.url()).searchParams.get('workspace'));
  assert.equal(await page.locator('#libraryTitle').textContent(),longName);
  await page.click('#workspaceToggle');
  assert(await page.evaluate(()=>document.querySelector('#library').scrollWidth<=innerWidth));
  await page.locator('#toast').waitFor({state:'hidden'});
  await snap('mobile-long-workspace');
  await page.setViewportSize({width:1360,height:860});
  await snap('long-workspace');
  await choose('');
  await snap('all-workspaces');
}
// Valid PDF with a large, unreferenced stream before the xref. The first
// page only needs objects at the two ends of the file.
function largePDF(file, mib) {
  const bytes=mib*1024**2, offsets=[0];
  let head='%PDF-1.7\n';
  function object(data) {
    offsets.push(head.length);
    head+=(offsets.length-1)+' 0 obj\n'+data+'\nendobj\n';
  }
  object('<< /Type /Catalog /Pages 2 0 R >>');
  object('<< /Type /Pages /Kids [3 0 R] /Count 1 >>');
  object('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F 4 0 R >> >> /Contents 5 0 R >>');
  object('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>');
  const text='BT /F 24 Tf 60 650 Td (First page) Tj ET';
  object('<< /Length '+text.length+' >>\nstream\n'+text+'\nendstream');
  offsets.push(head.length);
  head+='6 0 obj\n<< /Length '+bytes+' >>\nstream\n';
  fs.writeFileSync(file,head);
  fs.truncateSync(file,head.length+bytes);
  const end='\nendstream\nendobj\n';
  const xref='xref\n0 7\n0000000000 65535 f \n'+offsets.slice(1).map(n=>String(n).padStart(10,'0')+' 00000 n \n').join('');
  fs.appendFileSync(file,end+xref+'trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n'+(head.length+bytes+end.length)+'\n%%EOF\n');
}
let testingRangeRetry=false, stoppingWorker=null;
async function rangeTest(page,dir) {
  const file=path.join(dir,'large.pdf'), mib=Number(process.env.PDF_TEST_MIB || 8);
  largePDF(file,mib);
  const chooser=page.waitForEvent('filechooser');
  await page.click('#uploadPdf');
  await (await chooser).setFiles(file);
  const first=page.locator('.textLayer').getByText('First page');
  await first.waitFor({timeout:60000});
  // Cold tab: show loading even before the lazily imported PDF module arrives.
  // A retired build URL must request a whole-page refresh, not silently fail.
  const probeContext=await page.context().browser().newContext({locale:'zh-CN'});
  await probeContext.addCookies(await page.context().cookies());
  const probe=await probeContext.newPage();
  const retired=/\/assets\/[0-9a-f]{16}\/pdf\.js$/;
  const retiredHandler=async route=>{
    await new Promise(resolve=>setTimeout(resolve,500));
    await route.fulfill({status:404,body:'retired build'});
  };
  try {
    await probe.route(retired,retiredHandler);
    await probe.goto(page.url(),{waitUntil:'domcontentloaded'});
    await probe.locator('#pdfView .pdfLoading[role="status"]').waitFor();
    const refresh=probe.getByRole('button',{name:'刷新网页',exact:true});
    await refresh.waitFor();
    assert.match(await probe.locator('#pdfView .pdfLoadError').innerText(),/刷新整个网页/);
    await probe.unroute(retired,retiredHandler);
    await refresh.click();
    await probe.locator('.textLayer').getByText('First page').waitFor();
  } finally {await probeContext.close();}
  const parts=[];
  const pattern=/\/pdf\/1\/content$/;
  let injected=false, active=0, peak=0;
  const handler=async route=>{
    const requested=route.request().headers()['range'];
    const match=/^bytes=(\d+)-(\d+)$/.exec(requested);
    assert(match,requested);
    const start=+match[1],end=+match[2];
    assert(end>=start && end-start+1<=128*1024);
    parts.push(start);
    active++;
    peak=Math.max(peak,active);
    try {
      // Temporarily fail the first actual range, after making the loading
      // indicator observable. The reader must retry, not destroy the PDF.
      if (!injected) {
        injected=true;
        await new Promise(resolve=>setTimeout(resolve,300));
        return await route.fulfill({status:503,json:{error:'test temporary unavailable'}});
      }
      return await route.fulfill({response:await route.fetch()});
    } finally {active--;}
  };
  testingRangeRetry=true;
  await page.route(pattern,handler);
  const start=Date.now();
  await page.reload();
  await page.locator('.pdfLoading[role="status"]').first().waitFor();
  await first.waitFor();
  const elapsed=Date.now()-start;
  await page.click('#tocBtn');
  await page.getByText('此 PDF 没有书签').waitFor();
  await page.unroute(pattern,handler);
  testingRangeRetry=false;
  console.log('PDF reload',mib,'MiB padding, first text in',elapsed,'ms, ranges',parts);
  assert(injected && parts.includes(0) && parts.includes(mib*1024**2) && parts.length<=5);
  assert.equal(parts.filter(p=>p===parts[0]).length,2);
  assert(peak<=3);
  await page.waitForFunction(()=>document.querySelector('.pdfPage[data-page="1"]')?.getAttribute('aria-busy')!=='true');
  // Unit-level timing checks use the actual exported retry primitive and
  // short test deadlines rather than waiting 30 seconds for a real outage.
  const retryCases=await page.evaluate(async()=>{
    const script=document.querySelector('script[src$="/app.js"]');
    const {readWithRetry,limitedReads}=await import(new URL('pdf.js',script.src));
    const signal=new AbortController().signal;
    let attempts=0, timedOut=false;
    const success=await readWithRetry(s=>{
      if (++attempts===2) return Promise.resolve('ok');
      return new Promise((resolve,reject)=>s.addEventListener('abort',()=>{
        timedOut=s.reason.name==='TimeoutError';
        reject(s.reason);
      },{once:true}));
    },signal,15,[0]);
    let denied=0;
    try {
      await readWithRetry(async()=>{denied++;throw Object.assign(new Error('denied'),{status:403});},signal,100,[0,0]);
    } catch {}
    const controller=new AbortController();
    let cancelled=0, aborted=false;
    const retrying=readWithRetry(async()=>{
      cancelled++;
      throw Object.assign(new Error('temporary'),{status:503});
    },controller.signal,100,[1000]);
    setTimeout(()=>controller.abort(),10);
    try {await retrying;} catch(err){aborted=err.name==='AbortError';}
    let calls=0, active=0, peak=0;
    const read=limitedReads(async (start,end)=>{
      calls++; active++;
      peak=Math.max(active,peak);
      await new Promise(resolve=>setTimeout(resolve,10));
      active--;
      return start;
    },signal);
    const values=await Promise.all([0,0,1,2,3,4,5].map(n=>read(n,n+1)));
    const queuedController=new AbortController();
    let started=0;
    const queued=limitedReads(()=>new Promise((resolve,reject)=>{
      started++;
      queuedController.signal.addEventListener('abort',()=>reject(queuedController.signal.reason),{once:true});
    }),queuedController.signal);
    const settled=Promise.allSettled(Array.from({length:8},(_,i)=>queued(i,i+1)));
    await Promise.resolve();
    queuedController.abort();
    const rejected=(await settled).filter(r=>r.status==='rejected').length;
    return {attempts,timedOut,success,denied,cancelled,aborted,calls,peak,values,started,rejected};
  });
  assert.deepEqual(retryCases,{attempts:2,timedOut:true,success:'ok',denied:1,cancelled:1,aborted:true,
    calls:6,peak:3,values:[0,0,1,2,3,4,5],started:3,rejected:8});

  // A persistent fault presents a retry control. It must remount even when
  // the document ID and version are unchanged; no alternative reading mode.
  let permanent=0;
  const unavailable=async route=>{
    permanent++;
    await route.fulfill({status:503,json:{error:'test persistent unavailable'}});
  };
  testingRangeRetry=true;
  stoppingWorker="persistent range failure";
  await page.route(pattern,unavailable);
  await page.reload();
  const retryButton=page.locator('.pdfLoadError button');
  await retryButton.waitFor({timeout:10000});
  assert.equal(permanent,3);
  await page.unroute(pattern,unavailable);
  testingRangeRetry=false;
  await page.click('#compose');
  await page.fill('#body','未提交PDF批注');
  await retryButton.click();
  await first.waitFor();
  assert.equal(await page.inputValue('#body'),'未提交PDF批注');
  stoppingWorker=null;
  await page.fill('#body','');
  await page.click('#home');
}

async function dragPanel(page, selector, dx) {
  const handle = page.locator(selector+' .splitter');
  await handle.hover();
  const box = await handle.boundingBox();
  const x = box.x+box.width/2, y = box.y+box.height/2;
  await page.mouse.move(x,y);
  await page.mouse.down();
  await page.mouse.move(x+dx,y,{steps:8});
  await page.mouse.up();
}

async function sidePanelTest(page, snap) {
  const width = async selector => (await page.locator(selector).boundingBox()).width;
  const outline = page.locator('#chapters');
  const initial = await width('#reader');
  await page.click('#tocBtn');
  assert.equal(await page.locator('#chapters button').count(),4);
  assert(await width('#reader') < initial);
  const left = await width('#outline'), right = await width('aside');
  await dragPanel(page,'#outline',50);
  assert.equal(await width('#outline'),left+50);
  await dragPanel(page,'aside',-70);
  assert.equal(await width('aside'),right+70);
  assert.equal(await width('#reader'),1360-left-right-120);
  await snap('both-sides');
  await page.locator('#chapters button').last().click();
  assert(await outline.isVisible());
  await page.locator('#chapters button').first().click();
  await page.fill('#body','draft');
  page.once('dialog', dialog => dialog.dismiss());
  await page.click('#home b');
  assert(await page.isVisible('main'));
  await dragPanel(page,'aside',right+60);
  assert(!await page.isVisible('aside'));
  assert(await outline.isVisible());
  await page.click('#commentsTab');
  assert.equal(await width('aside'),right+70);
  assert.equal(await page.inputValue('#body'),'draft');
  await page.fill('#body','');
  await dragPanel(page,'#outline',-left-40);
  assert(!await outline.isVisible());
  await page.click('#tocBtn');
  assert.equal(await width('#outline'),left+50);
  await page.setViewportSize({width:860,height:760});
  await page.waitForFunction(() => document.querySelector('#reader').offsetWidth >= 290);
  await snap('both-narrow');
  await page.setViewportSize({width:1360,height:860});
  await page.click('#tocBtn');
  assert(!await outline.isVisible());
  await page.click('#toggle');
  assert(!await page.isVisible('aside'));
  await snap('both-closed');
  await page.click('#commentsTab');
  await page.press('aside .splitter','ArrowRight');
  assert.equal(await width('aside'),right+54);
  await dragPanel(page,'aside',right+54-300);
  assert.equal(await width('aside'),300);
  await snap('narrow-comments');
  await dragPanel(page,'aside',300-right);
}

async function test() {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(),'review-qa-'));
  const args = ['-m','reviewhub','--data',dir];
  execFileSync(py, [...args, 'demo']);
  execFileSync(py,[...args,'publish','architecture','examples/architecture.html','--title','把审阅留在自己的服务器上']);
  const server = spawn(py, [...args, 'serve','--port','0'],{stdio:['ignore','pipe','inherit']});
  let browser, page;
  const errors = [];
  try {
    let url;
    for await (const line of createInterface({input:server.stdout})) {
      if (line.startsWith('http://')) {url=line;break;}
    }
    assert(url);
    browser = await chromium.launch({executablePath:process.env.CHROME,
      args:['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream']});
    for (const [locale,lang] of [['zh-TW','zh-CN'],['fr-FR','en']]) {
      const login = await browser.newPage({locale,viewport:{width:360,height:760}});
      await login.goto(new URL('/',url).href);
      await login.locator('#login').waitFor({timeout:5000});
      assert.equal(await login.inputValue('#language'),lang);
      await login.close();
    }
    page = await browser.newPage({locale:'en-US',viewport:{width:1360,height:860}});
    page.setDefaultTimeout(6000);
    page.on('pageerror', e=>{
      // PDF.js 6.5.438 can throw its own ensureNotTerminated error in the
      // parsing worker when an in-flight initial load is explicitly destroyed.
      // Accept only this vendor exception during the two deliberate teardown
      // tests below. Any other message, stack or phase still fails this suite.
      if (stoppingWorker && e.message==='Worker was terminated' &&
          /at ensureNotTerminated .*[/]pdfjs[/]pdf\.worker\.min\.mjs:/.test(e.stack || '')) {
        console.log('Expected PDF.js worker termination during',stoppingWorker);
      } else errors.push(e.message);
    });
    page.on('console', m=>{ if(m.type()==='error' && !(m.text().includes('401') && m.location().url.endsWith('/api/docs')) && !(testingRangeRetry && m.text().includes('503') && m.location().url.endsWith('/content'))) errors.push(m.text()); });
    await page.goto(url);
    assert(!page.url().includes('token='));
    const snap = async name => { if(process.env.SHOTS) await page.screenshot({path:path.join(process.env.SHOTS,name+'.png')}); };
    await page.locator('#library').waitFor();
    assert.equal(await page.locator('#documents .docRow').count(),2);
    assert.equal(await page.locator('#libraryTitle').textContent(),'Library');
    await snap('library-en');
    await page.selectOption('#language','de');
    assert.equal(await page.locator('#libraryTitle').textContent(),'Bibliothek');
    assert.equal(await page.locator('#search').getAttribute('aria-label'),'Titel oder ID suchen');
    await page.reload();
    await page.locator('#library').waitFor();
    assert.equal(await page.inputValue('#language'),'de');
    assert.equal(await page.evaluate(()=>document.documentElement.lang),'de');
    await snap('library-de');
    await page.selectOption('#language','zh-CN');
    assert.equal(await page.evaluate(()=>localStorage.getItem('reviewhub-language')),'zh-CN');
    assert.equal(await page.locator('#libraryTitle').textContent(),'文档库');
    await snap('library');
    await page.fill('#search','自己的服务器');
    assert.equal(await page.locator('#documents .docRow').count(),1);
    await page.fill('#search','');
    await page.click('#pendingFilter');
    assert.equal(await page.locator('#documents .docRow').count(),0);
    await page.click('#pendingFilter');
    await page.click('#documents .docRow[data-id="first-review"]');
    const frame = page.frameLocator('iframe');
    const para = frame.locator('[data-block-id=first-quote]');
    await para.waitFor();
    const cookie = (await page.context().cookies()).find(c=>c.name.startsWith('rh_local_'));
    assert(cookie && cookie.httpOnly && cookie.sameSite==='Strict');
    assert.equal(await page.evaluate(()=>document.cookie),'');
    await page.reload();
    await para.waitFor();

    assert.equal(await page.locator('header #home.brand').innerText(),'ReviewHub');
    assert.equal(await page.locator('header').getByText('文档库',{exact:true}).count(),0);
    await snap('reader');
    await sidePanelTest(page,snap);
    await page.click('#fontBtn');
    await page.frames()[1].waitForFunction(()=>document.documentElement.classList.contains('large'));
    await page.click('#fontBtn');
    await page.click('#panelBtn');
    assert(!await page.locator('aside').isVisible());
    await page.click('#panelBtn');
    const selectHTML = async () => {
      // Drag in the article frame so the browser transfers focus from the
      // composer and emits real selection changes, including on re-selection.
      await para.scrollIntoViewIfNeeded();
      const {x,y,width}=await para.boundingBox();
      await page.mouse.move(x+1,y+14);
      await page.mouse.down();
      await page.mouse.move(x+Math.min(width-8,235),y+14,{steps:6});
      await page.mouse.up();
      await page.locator('#selectionTools').waitFor();
    };
    await selectHTML();
    assert.deepEqual(await page.locator('#selectionTools button').allTextContents(),['提问','讨论','修改建议','删除']);
    await snap('selection');
    await page.click('[data-action=discuss]');
    assert.equal(await page.getAttribute('.tags [data-tag=discuss]','aria-pressed'),'true');
    await page.fill('#body','draft');
    await selectHTML();
    await page.click('[data-action=delete]');
    await page.frames()[1].waitForFunction(()=>CSS.highlights.get('strike')?.size===1);
    assert.equal(await page.inputValue('#body'),'draft');
    await page.fill('#body','');
    await page.reload();
    await para.waitFor();
    await page.frames()[1].waitForFunction(()=>CSS.highlights.get('strike')?.size===1);
    await snap('html-strike');
    await page.getByRole('button',{name:'解决',exact:true}).click();
    await page.frames()[1].waitForFunction(()=>CSS.highlights.get('strike')?.size===0);
    await page.getByRole('button',{name:'重新打开',exact:true}).click();
    await page.frames()[1].waitForFunction(()=>CSS.highlights.get('strike')?.size===1);
    page.once('dialog',d=>d.dismiss());
    await page.click('.deleteComment');
    assert.equal(await page.locator('article').count(),1);
    page.once('dialog',d=>d.accept());
    await page.click('.deleteComment');
    await page.frames()[1].waitForFunction(()=>CSS.highlights.get('strike')?.size===0);
    await page.reload();
    await para.waitFor();
    assert.equal(await page.locator('article').count(),0);
    await page.setViewportSize({width:360,height:760});
    await selectHTML();
    // Leave room for the native Copy / Look Up menu on either side of the text.
    const checkSelectionTools = async (reader,selection) => {
      const tools = await page.locator('#selectionTools').boundingBox();
      assert(tools.x>=0 && tools.x+tools.width<=page.viewportSize().width);
      assert(Math.abs(tools.x+tools.width/2-reader.x-reader.width/2)<1);
      assert(tools.y>=reader.y && tools.y+tools.height<=reader.y+reader.height);
      assert(tools.y+tools.height<=selection.y-80 || tools.y>=selection.y+selection.height+80);
    };
    const checkHTMLTools = async () => {
      const reader = await page.locator('iframe').boundingBox();
      const {top,height} = await para.evaluate(()=>getSelection().getRangeAt(0).getBoundingClientRect().toJSON());
      await checkSelectionTools(reader,{y:reader.y+top,height});
    };
    await checkHTMLTools();
    await para.evaluate(el=>{
      getSelection().removeAllRanges();
      el.scrollIntoView({block:'start'});
    });
    await page.locator('#selectionTools').waitFor({state:'hidden'});
    await selectHTML();
    await checkHTMLTools();
    await snap('mobile-selection');
    await page.click('[data-action=question]');
    await page.locator('#body:focus').waitFor();
    await page.setViewportSize({width:1360,height:860});
    await page.locator('#quote').waitFor();
    await page.fill('#body','第一版的批注怎样保留？');
    await page.click('#record');
    await page.waitForSelector('#record.active');
    const selected = await page.locator('#quote').textContent();
    await page.selectOption('#language','de');
    assert(await page.locator('#record.active').isVisible());
    assert.equal(await page.inputValue('#body'),'第一版的批注怎样保留？');
    assert.equal(await page.locator('#quote').textContent(),selected);
    await page.selectOption('#language','zh-CN');
    await page.waitForTimeout(1250);
    await page.locator('#meter').waitFor();
    await snap('record');
    await page.click('#record');
    await page.locator('#sound audio').waitFor();
    await page.click('#submit');
    await page.locator('#threads article').waitFor();
    const category = page.locator('#threads .badge select');
    const original = await category.inputValue();
    for (const value of [original === 'edit' ? 'discuss' : 'edit', original]) {
      await category.selectOption(value);
      await page.locator('#threads .badge[data-tag="'+value+'"]').waitFor();
    }
    assert.equal(await page.locator('.aiAnswer').count(),0);
    await page.frames()[1].waitForFunction(()=>CSS.highlights.get('saved')?.size===1);
    await para.evaluate(()=>document.addEventListener('click', e=>{
      window.__click=[e.clientX,e.clientY,getSelection().isCollapsed,[...CSS.highlights.get('saved')][0].getBoundingClientRect().toJSON()];
    },{once:true}));
    await para.click({position:{x:12,y:14}});
    await page.locator('#threads .selected').waitFor().catch(async err=>{console.error(await para.evaluate(()=>window.__click));throw err;});
    await page.locator('article .quote').click();
    await page.frames()[1].waitForFunction(()=> CSS.highlights.has('quote'));
    await page.getByText('播放语音',{exact:false}).click();
    await page.waitForFunction(()=>document.querySelector('#threads audio')?.readyState>=1);
    await page.getByRole('button',{name:'回复',exact:true}).click();
    await page.getByLabel('回复内容').fill('回到顶部的 v1 即可。');
    await page.selectOption('#language','en');
    assert.equal(await page.getByLabel('Reply text').inputValue(),'回到顶部的 v1 即可。');
    await page.selectOption('#language','zh-CN');
    await page.getByRole('button',{name:'发送回复'}).click();
    await page.locator('.reply').waitFor();
    await page.getByRole('button',{name:'解决',exact:true}).click();
    await page.getByText('重新打开').waitFor();
    await page.locator('#toast').waitFor({state:'hidden'});
    await snap('thread');
    const download = page.waitForEvent('download');
    await page.click('#export');
    const json = JSON.parse(fs.readFileSync(await (await download).path()));
    assert.equal(json.comments.length,1);
    assert.equal(json.comments[0].replies.length,1);
    if (process.env.TEST_CONVERT) {
      const packet = path.join(dir,'one.json');
      execFileSync(py,[...args,'packet','first-review','1',json.comments[0].id,'agy',packet,'--convert']);
      const native = JSON.parse(fs.readFileSync(packet));
      assert.equal(native.params.prompt[1].mimeType,'audio/wav');
      assert.equal(Buffer.from(native.params.prompt[1].data,'base64').subarray(0,4).toString(),'RIFF');
    }
    // Edit a resolved comment, keeping its quote, replies and unrelated draft intact.
    const posted = json.comments[0], edit = page.locator('.editComment');
    await page.fill('#body','另一个草稿');
    await edit.click();
    assert.equal(await page.inputValue('#body'),posted.body);
    await page.click('#sound .discard');
    await page.fill('#body','放弃这次编辑');
    await page.click('#cancelEdit');
    assert.equal(await page.inputValue('#body'),'另一个草稿');
    await edit.click();
    await page.click('#sound .listen');
    await page.waitForFunction(()=>document.querySelector('#sound audio')?.readyState>=1);
    await page.fill('#body','更新的批注');
    await page.click('#record');
    await page.waitForSelector('#record.active');
    await page.waitForTimeout(1150);
    await page.click('#record');
    await page.locator('#sound .clipRow').nth(1).waitFor();
    await snap('edit');
    await page.click('#submit');
    await page.locator('article .listen').nth(1).waitFor();
    assert.equal(await page.inputValue('#body'),'另一个草稿');
    await page.fill('#body','');
    await page.reload();
    await page.locator('article .listen').nth(1).waitFor();
    assert.equal(await page.locator('article').getAttribute('data-id'),posted.id);
    assert.equal(await page.locator('article .quote').textContent(),selected);
    await page.getByText('更新的批注',{exact:true}).waitFor();
    await page.getByText('重新打开').waitFor();
    await page.locator('.reply').waitFor();
    await page.locator('article .listen').nth(1).click();
    await page.waitForFunction(()=>document.querySelector('#threads audio')?.readyState>=1);
    await page.setViewportSize({width:360,height:760});
    await page.click('#toggle');
    await edit.click();
    await snap('edit-mobile');
    await page.locator('#sound .discard').first().click();
    await page.click('#submit');
    await page.locator('#editDialog').waitFor({state:'hidden'});
    assert.equal(await page.locator('article .listen').count(),1);
    assert.notEqual(await page.locator('article .listen').getAttribute('data-clip'),posted.audio.id);
    await page.setViewportSize({width:1360,height:860});
    fs.mkdirSync(path.join(dir,'attachments'));
    fs.mkdirSync(path.join(dir,'assets'));
    fs.writeFileSync(path.join(dir,'attachments','notes.txt'),'version two');
    fs.writeFileSync(path.join(dir,'assets','sample.png'),Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=','base64'));
    fs.writeFileSync(path.join(dir,'new.html'),`<img src="assets/sample.png"><a href="attachments/notes.txt" download>Notes</a>
      <h1>修订版</h1><script>parent.location="https://invalid.test"</script>
      <img src="https://invalid.test/x" onerror="alert(1)">
      <p id="line">Before <math><msub><mi>x</mi><mn>1</mn></msub></math> after</p>
      <div class="equation"><math display="block"><mrow>${'<mi>x</mi><mo>+</mo>'.repeat(32)}
      <mfrac><mi>a</mi><mi>b</mi></mfrac></mrow></math><span class="eq-no">(1)</span></div>`);
    execFileSync(py,[...args,'publish','first-review',path.join(dir,'new.html'),'--title','修订版','--base','1']);
    await page.click('#reload');
    await page.locator('#version option[value="2"]').waitFor({state:'attached'});
    await page.selectOption('#version','2');
    await frame.getByText('修订版').waitFor();
    assert.equal(await page.locator('#threads article').count(),0);
    assert.equal(await frame.locator('script').count(),1);
    assert.equal(await frame.locator('img').count(),1);
    await frame.locator('img[src]').waitFor({state:'attached',timeout:6000});
    await frame.locator('img').evaluate(img=>img.decode());
    const pendingDownload = page.waitForEvent('download');
    await frame.getByRole('button',{name:/notes.txt/}).click();
    const fileDownload = await pendingDownload;
    assert.equal(fileDownload.suggestedFilename(),'notes.txt');
    assert.equal(fs.readFileSync(await fileDownload.path(),'utf8'),'version two');
    const mathFrame = page.frames()[1];
    assert(await frame.locator('msub').evaluate(el =>
      el.namespaceURI === 'http://www.w3.org/1998/Math/MathML' &&
      el.lastElementChild.getBoundingClientRect().top > el.firstElementChild.getBoundingClientRect().top));
    await page.locator('iframe').evaluate(el => el.contentWindow.postMessage({type:'marks',items:[
      {id:'new',anchor:{exact:'x1',blockId:'line'}},
      {id:'old',anchor:{exact:'after',prefix:'Before  ',blockId:'line'}},
      {id:'across',anchor:{exact:'Before  after',blockId:'line'}}
    ]},'*'));
    await mathFrame.waitForFunction(()=>CSS.highlights.get('saved')?.size===3);
    assert.deepEqual(await mathFrame.evaluate(()=>[...CSS.highlights.get('saved')].map(String)),
      ['x1','after','Before x1 after']);
    await page.setViewportSize({width:390,height:844});
    assert(await frame.locator('.math-block').evaluate(el =>
      el.scrollWidth > el.clientWidth && document.documentElement.scrollWidth <= innerWidth &&
      el.nextElementSibling.getBoundingClientRect().right <= innerWidth));
    await page.selectOption('#version','1');
    await para.waitFor();
    await page.locator('#toast').waitFor({state:'hidden'});
    assert(!await page.locator('#filters').isVisible());
    await snap('mobile');
    await page.click('#tocBtn');
    await snap('mobile-outline');
    await page.locator('#reader').click({position:{x:380,y:120}});
    assert(!await page.isVisible('#chapters'));
    await page.click('#tocBtn');
    await page.locator('#chapters button').first().click();
    assert(!await page.isVisible('#chapters'));
    await page.click('#toggle');
    await page.locator('.reply').waitFor();
    await snap('mobile-thread');
    for (const lang of ['de','en','zh-CN']) {
      await page.selectOption('#language',lang);
      assert.equal(await page.locator('.reply p').innerText(),'回到顶部的 v1 即可。');
      assert(await page.evaluate(()=>['header','#composer','#threads'].every(s=>{
        const node=document.querySelector(s);
        return node.scrollWidth<=node.clientWidth+1;
      })), 'Horizontal overflow in '+lang);
      await snap('mobile-thread-'+lang);
    }
    assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
    const logo = await page.locator('#home svg').boundingBox();
    await page.mouse.click(logo.x+logo.width/2,logo.y+logo.height/2);
    await page.locator('#library').waitFor();
    await snap('mobile-library');
    assert(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
    await page.setViewportSize({width:1360,height:860});
    await page.click('#documents .docRow[data-id="architecture"]');
    await frame.getByText('把审阅留在自己的服务器上',{exact:true}).waitFor();
    await page.locator('#toast').waitFor({state:'hidden'});
    await snap('plan');
    await workspaceTest(page,snap);
    await page.click('#workspaceList .workspaceItem[data-id="default"]');
    await rangeTest(page,dir);
    const sample = await browser.newPage();
    await sample.setContent(Array.from({length:24},(_,i)=>
      '<h1 style="break-before:page">Chapter '+(i+1)+'</h1><p>Repeat</p>').join(''));
    const buffer = await sample.pdf({outline:true,tagged:true});
    await sample.close();
    const chooser = page.waitForEvent('filechooser');
    await page.click('#uploadPdf');
    await (await chooser).setFiles({name:'论文.pdf',mimeType:'application/pdf',buffer});
    const pdfPage = n=>page.locator('.pdfPage[data-page="'+n+'"]');
    await pdfPage(1).locator('.textLayer span').first().waitFor();
    assert.equal(await page.locator('.pdfPage').count(),24);
    assert(await page.locator('.pdfPage canvas').count()<5);
    await page.setViewportSize({width:390,height:844});
    const pdfText = pdfPage(1).getByText('Repeat');
    await pdfText.dblclick();
    await page.locator('#selectionTools').waitFor();
    await checkSelectionTools(await page.locator('.pdfScroll').boundingBox(),await pdfText.boundingBox());
    await page.keyboard.press('Escape');
    await page.setViewportSize({width:1360,height:860});
    await page.mouse.move(350,520);
    await page.mouse.wheel(0,1200);
    await page.waitForFunction(()=>+document.querySelector('#pdfView input').value>=2);
    await page.click('#tocBtn');
    await page.getByRole('button',{name:'Chapter 14',exact:true}).click();
    await pdfPage(14).getByText('Repeat').waitFor();
    await page.waitForFunction(()=>document.querySelector('#pdfView input').value==='14');
    assert(await page.isVisible('#chapters'));
    assert.equal(await pdfPage(1).locator('canvas').count(),0);
    const selectPDF = n=>pdfPage(n).getByText('Repeat').dblclick();
    await selectPDF(14);
    await page.click('[data-action=edit]');
    await page.locator('#quote').waitFor();
    assert.equal(await page.getAttribute('.tags [data-tag=edit]','aria-pressed'),'true');
    await page.fill('#body','Review page fourteen');
    await page.click('#submit');
    await page.locator('#threads .quote').waitFor();
    await page.fill('#pdfView input','2');
    await page.press('#pdfView input','Enter');
    await pdfPage(2).getByText('Repeat').waitFor();
    await selectPDF(2);
    await page.click('[data-action=delete]');
    await page.waitForFunction(()=>CSS.highlights.get('pdfStrike')?.size===1);
    await snap('pdf-strike');
    await page.click('#pdfView button[aria-label="放大"]');
    await page.waitForFunction(()=>CSS.highlights.get('pdfStrike')?.size===1);
    await page.reload();
    await pdfPage(1).locator('.textLayer span').first().waitFor();
    await page.click('article:has(.badge[data-tag=edit]) .quote');
    await page.waitForFunction(()=>CSS.highlights.get('pdfFocus')?.size===1);
    assert.equal(await page.inputValue('#pdfView input'),'14');
    assert.equal(await page.evaluate(()=>CSS.highlights.get('pdfStrike').size),0);
    await page.click('article:has(.badge[data-tag=delete]) .quote');
    await page.waitForFunction(()=>CSS.highlights.get('pdfStrike')?.size===1);
    assert.equal(await page.inputValue('#pdfView input'),'2');
    page.once('dialog',d=>d.accept());
    await page.click('article:has(.badge[data-tag=delete]) .deleteComment');
    await page.waitForFunction(()=>CSS.highlights.get('pdfStrike')?.size===0);
    assert.equal(await page.locator('article').count(),1);
    // Real PDF revision: stored old selection anchors remain isolated.
    const revision=await browser.newPage();
    await revision.setContent('<h1>Revision two</h1><p>New text</p>');
    const revised=await revision.pdf({tagged:true});
    await revision.close();
    page.once('dialog',d=>d.accept());
    const second=page.waitForEvent('filechooser');
    await page.click('#pdfUpdate');
    await (await second).setFiles({name:'论文新版.pdf',mimeType:'application/pdf',buffer:revised});
    await page.locator('.pdfPage .textLayer').getByText('Revision two').waitFor();
    assert.equal(await page.inputValue('#version'),'2');
    assert.equal(await page.locator('article').count(),0);
    await page.selectOption('#version','1');
    await pdfPage(1).getByText('Repeat').waitFor();
    assert.equal(await page.locator('article').count(),1);

    // Cancel an in-flight second-version range when the user switches back.
    let started=0;
    const version2=/\/pdf\/2\/content$/;
    const delayed=async route=>{
      started++;
      await new Promise(resolve=>setTimeout(resolve,600));
      try {await route.continue();} catch {} // canceled by version switch
    };
    await page.route(version2,delayed);
    const inFlight=page.waitForRequest(version2);
    await page.selectOption('#version','2');
    await inFlight;
    await page.locator('.pdfLoading[role="status"]').first().waitFor();
    stoppingWorker='switch while initial range pending';
    const abortedRange=page.waitForEvent('requestfailed',{predicate:r=>version2.test(r.url())});
    await page.selectOption('#version','1');
    await abortedRange;
    await pdfPage(1).getByText('Repeat').waitFor();
    await page.waitForTimeout(700);
    await page.unroute(version2,delayed);
    stoppingWorker=null;
    assert(started>=1);
    assert.equal(await page.inputValue('#version'),'1');
    assert.equal(await page.locator('.pdfPage .textLayer').getByText('Revision two').count(),0);
    assert.equal(await page.locator('article').count(),1);
    await page.click('#home');
    await page.click('#logout');
    await page.locator('#login').waitFor();
    assert.deepEqual(errors,[]);
    await answerTest(browser);
    console.log('Browser PASS · continuous PDF / bookmarks / range loading / deletion / languages / selection / voice / playback / thread / revisions / MathML / isolation / mobile / workspaces / lock / simulated AI answer');
  } catch(e) {
    console.error(errors, page && await page.locator('body').innerText().catch(()=>''));
    throw e;
  } finally {
    server.kill();
    fs.rmSync(dir,{recursive:true,force:true});
    await page?.close();
    await browser?.close();
  }
}
test().catch(e=>{console.error(e);process.exitCode=1;});
