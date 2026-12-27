// Mozilla PDF.js 6.5.438 legacy build, Apache-2.0 (see pdfjs/LICENSE).
import {getDocument, GlobalWorkerOptions, PDFDataRangeTransport, TextLayer} from './pdfjs/pdf.min.mjs';
const {tr} = ReviewLocale;
GlobalWorkerOptions.workerSrc = '/pdfjs/pdf.worker.min.mjs';

function open(size, chunk, read, fail) {
  const transport = new PDFDataRangeTransport(size, null);
  transport.requestDataRange = async (start,end) => {
    try {
      const bytes = new Uint8Array(end-start);
      for (let i=start; i<end; i+=chunk) {
        const data = await read(i,Math.min(i+chunk,end));
        bytes.set(new Uint8Array(data),i-start);
      }
      transport.onDataRange(start,bytes);
    } catch (err) { fail(err); task.destroy(); }
  };
  const task = getDocument({range:transport,rangeChunkSize:chunk,disableStream:true,
    cMapUrl:location.origin+'/pdfjs/cmaps/',cMapPacked:true,
    standardFontDataUrl:location.origin+'/pdfjs/standard_fonts/',
    disableAutoFetch:true,useWasm:false,isEvalSupported:false,maxImageSize:32000000});
  return task;
}

export async function check(file) {
  const task = open(file.size,1048576,(a,b)=>file.slice(a,b).arrayBuffer(),()=>{});
  try {
    const pdf = await task.promise;
    await pdf.getPage(1);
  } catch { throw new Error(tr('pdfInvalid')); }
  finally { await task.destroy(); }
}

export function reader(root,doc,api,select,update,toast) {
  root.innerHTML = '<nav><input type="number" min="1" aria-label="页码"> / <span>…</span><button aria-label="缩小">−</button><button aria-label="放大">+</button><button id="pdfUpdate">上传新版</button></nav><div class="pdfScroll"></div>';
  const [minus,plus,revise] = root.querySelectorAll('button');
  const input = root.querySelector('input'), scroll = root.lastElementChild;
  const {size,chunk} = doc.pdf;
  const controller = new AbortController();
  function labels() {
    for (const [control,id] of [[input,'pdfPage'],[minus,'pdfOut'],[plus,'pdfIn']])
      control.setAttribute('aria-label',tr(id));
    revise.textContent=tr('pdfRevise');
  }
  labels();
  document.addEventListener('reviewhub-language',labels,{signal:controller.signal});
  const task = open(size,chunk,async start => {
    const blob = await api('docs/'+doc.id+'/pdf/'+doc.version+'/'+start/chunk,null,
      {binary:true,signal:controller.signal});
    return blob.arrayBuffer();
  },err=>{if (!controller.signal.aborted) toast(err.message);});
  // Keep lightweight page slots for scrolling. Only nearby slots own a canvas,
  // text layer or render task. Estimate unread page heights from page one.
  const strip=document.createElement('div'), active=new Map(), dimensions=new Map();
  strip.className='pdfStrip';
  let pdf, zoom=1, width=0, generation=0, comments=[], outline, focused, frameId;
  const slot = n => strip.children[n-1];
  const locate = a => {
    const [kind,page,pos] = (a?.blockId || '').split(':');
    const layer = active.get(+page)?.layer;
    if (!layer || kind!=='pdf' || !a.exact || !/^\d+$/.test(pos)) return;
    const range = new Range(), walker = document.createTreeWalker(layer,NodeFilter.SHOW_TEXT);
    let start=+pos, end=start+a.exact.length, node;
    while ((node=walker.nextNode())) {
      if (start>=0 && start<node.length) range.setStart(node,start);
      if (end<=node.length) {
        range.setEnd(node,end);
        if (range.toString()===a.exact) return range;
        break;
      }
      start-=node.length;
      end-=node.length;
    }
  };
  function mark(items) {
    if (items!==comments && !items.some(item=>item.anchor===focused)) focused=null;
    comments=items;
    if (!CSS.highlights) return;
    const saved = new Highlight(), strike = new Highlight();
    for (const item of items) {
      const r = locate(item.anchor);
      if (r) (item.strike ? strike : saved).add(r);
    }
    CSS.highlights.set('pdfSaved',saved);
    CSS.highlights.set('pdfStrike',strike);
    const r=locate(focused);
    if (r) CSS.highlights.set('pdfFocus',new Highlight(r));
    else CSS.highlights.delete('pdfFocus');
  }
  function pageAt(y) {
    let lo=1, hi=strip.childElementCount;
    while (lo<hi) {
      const mid=Math.ceil((lo+hi)/2);
      if (slot(mid).offsetTop<=y) lo=mid;
      else hi=mid-1;
    }
    return lo;
  }
  function updatePage() {
    if (!strip.isConnected || document.activeElement===input) return;
    const bottom=scroll.scrollTop+scroll.clientHeight>=scroll.scrollHeight-1;
    input.value=bottom && scroll.scrollTop>0 ? pdf.numPages :
      pageAt(scroll.scrollTop+scroll.clientHeight*.3);
  }
  function scaleFor(view) {
    return Math.min(4,Math.max(.05,width/view.width));
  }
  function measure(n,view) {
    const box=slot(n), scale=scaleFor(view);
    box.style.height=view.height*scale+'px';
    box.style.width=view.width*scale+'px';
  }
  function release(n) {
    const job=active.get(n);
    if (!job) return;
    active.delete(n);
    job.render?.cancel();
    job.text?.cancel();
    slot(n).replaceChildren();
  }
  async function paint(n,job) {
    const box=slot(n);
    let page;
    try {
      page=await pdf.getPage(n);
      if (active.get(n)!==job) return;
      const view=page.getViewport({scale:1});
      dimensions.set(n,view);
      measure(n,view);
      const scale=scaleFor(view), viewport=page.getViewport({scale});
      const canvas=document.createElement('canvas'), text=document.createElement('div');
      box.style.setProperty('--total-scale-factor',scale*page.userUnit);
      text.className='textLayer';
      const ratio=Math.min(devicePixelRatio,Math.sqrt(12000000/(viewport.width*viewport.height)),8192/Math.max(viewport.width,viewport.height));
      canvas.width=Math.ceil(viewport.width*ratio);
      canvas.height=Math.ceil(viewport.height*ratio);
      box.replaceChildren(canvas,text);
      job.render=page.render({canvas,viewport,transform:[ratio,0,0,ratio,0,0]});
      job.text=new TextLayer({container:text,viewport,textContentSource:page.streamTextContent()});
      await Promise.all([job.render.promise,job.text.render()]);
      if (active.get(n)!==job) return;
      job.layer=text;
      mark(comments);
      schedule();
      return viewport;
    } catch (err) {
      if (active.get(n)===job) { box.textContent=tr('pdfFailure'); console.error(err); }
    } finally {
      page?.cleanup();
    }
  }
  function ensure(n) {
    if (!active.has(n)) {
      const job={};
      active.set(n,job);
      job.ready=paint(n,job);
    }
    return active.get(n).ready;
  }
  function visiblePages() {
    if (!strip.isConnected) return;
    const y=scroll.scrollTop, h=scroll.clientHeight;
    const first=pageAt(y-h*.25), last=pageAt(y+h*1.25);
    let released=false;
    for (const n of active.keys()) {
      if (n<first || n>last) {
        release(n);
        released=true;
      }
    }
    for (let n=first; n<=last; n++) ensure(n);
    if (released) mark(comments);
    updatePage();
  }
  function schedule() {
    if (frameId) return;
    frameId=requestAnimationFrame(()=>{frameId=null;visiblePages();});
  }
  function layout() {
    if (!strip.isConnected) return;
    const nextWidth=Math.max(1,scroll.clientWidth-18)*zoom;
    if (nextWidth===width) return schedule();
    const n=pageAt(scroll.scrollTop), box=slot(n);
    const fraction=(scroll.scrollTop-box.offsetTop)/Math.max(1,box.offsetHeight);
    width=nextWidth;
    select(null);
    for (const page of active.keys()) release(page);
    mark(comments);
    const first=dimensions.get(1);
    strip.style.setProperty('--page-height',first.height*scaleFor(first)+'px');
    strip.style.width=width+'px';
    for (const [num,view] of dimensions) measure(num,view);
    scroll.scrollTop=box.offsetTop+fraction*box.offsetHeight;
    visiblePages();
  }
  const resize=new ResizeObserver(layout);
  async function init() {
    scroll.textContent=tr('pdfLoad');
    try {
      pdf=await task.promise;
      const first=await pdf.getPage(1);
      if (controller.signal.aborted) return;
      dimensions.set(1,first.getViewport({scale:1}));
      input.max=root.querySelector('nav span').textContent=pdf.numPages;
      for (let n=1;n<=pdf.numPages;n++) {
        const box=document.createElement('div');
        box.className='pdfPage';
        box.dataset.page=n;
        strip.append(box);
      }
      scroll.replaceChildren(strip);
      layout();
      resize.observe(scroll);
    } catch (err) {
      if (!controller.signal.aborted) { scroll.textContent=tr('pdfFailure'); console.error(err); }
    }
  }
  const ready=init();
  // Resolve destinations only on click. External URLs and PDF actions stay inert.
  async function bookmarks() {
    const pdf = await task.promise;
    const entries = [];
    function append(nodes, depth) {
      if (depth > 32) return;
      for (const {title,dest,items} of nodes || []) {
        if (entries.length >= 2000) break;
        entries.push({title:title.slice(0,256) || '…',depth,dest});
        append(items,depth+1);
      }
    }
    append(outline ??= await pdf.getOutline() || [],0);
    return entries;
  }
  async function goTo(dest) {
    const current = ++generation;
    try {
      const pdf = await task.promise;
      if (typeof dest === 'string') dest = await pdf.getDestination(dest);
      if (!Array.isArray(dest) || dest[0] == null) throw new Error();
      const index = Number.isInteger(dest[0]) ? dest[0] : await pdf.getPageIndex(dest[0]);
      if (!Number.isInteger(index) || index<0 || index>=pdf.numPages) throw new Error();
      if (current===generation) show(index+1,null,dest);
    } catch {
      if (current===generation) toast(tr('bookmarkError'));
    }
  }
  async function show(n,anchor,dest) {
    const current=++generation;
    await ready;
    if (current!==generation || !strip.isConnected) return;
    n=Math.max(1,Math.min(pdf.numPages,Math.floor(n)||1));
    focused=anchor;
    select(null);
    scroll.scrollTo(0,slot(n).offsetTop);
    visiblePages();
    const viewport=await ensure(n);
    if (!viewport || current!==generation || !active.has(n)) return;
    if (anchor) {
      const r=locate(anchor);
      if (!r) return toast(tr('unmatched'));
      r.startContainer.parentElement.scrollIntoView({block:'nearest',inline:'nearest'});
      const top=r.getBoundingClientRect().top-scroll.getBoundingClientRect().top+scroll.scrollTop;
      scroll.scrollTop=Math.max(slot(n).offsetTop,top-scroll.clientHeight*.3);
    } else if (dest) {
      const mode=dest[1]?.name;
      const top=mode==='XYZ' ? dest[3] : ['FitH','FitBH'].includes(mode) ? dest[2] : null;
      if (Number.isFinite(top)) scroll.scrollTop=slot(n).offsetTop+viewport.convertToViewportPoint(0,top)[1];
    }
    mark(comments);
    updatePage();
  }
  scroll.addEventListener('scroll',()=>{select(null);schedule();},{signal:controller.signal});
  document.addEventListener('selectionchange',()=>{
    const s=getSelection();
    if (!s.rangeCount || s.isCollapsed) return select(null);
    const r=s.getRangeAt(0);
    const node=r.commonAncestorContainer;
    const layer=(node.nodeType===1 ? node : node.parentElement)?.closest('.textLayer');
    if (!layer || !strip.contains(layer)) return select(null);
    const exact=r.toString();
    if (!exact.trim() || exact.length>65536) return select(null);
    const before=new Range();
    before.selectNodeContents(layer);
    before.setEnd(r.startContainer,r.startOffset);
    select({exact,blockId:'pdf:'+layer.parentElement.dataset.page+':'+before.toString().length},r.getBoundingClientRect());
  },{signal:controller.signal});
  input.onchange=()=>show(+input.value);
  input.onkeydown=e=>{if(e.key==='Enter') input.blur();};
  minus.onclick=()=>{zoom=Math.max(.5,zoom/1.25);layout();};
  plus.onclick=()=>{zoom=Math.min(4,zoom*1.25);layout();};
  revise.onclick=update;
  return {mark,bookmarks,goTo,jump:a=>show(+a.blockId.split(':')[1],a),close(){
    generation++;
    controller.abort();
    cancelAnimationFrame(frameId);
    resize.disconnect();
    for (const n of active.keys()) release(n);
    task.destroy();
    for (const key of ['pdfSaved','pdfStrike','pdfFocus']) CSS.highlights?.delete(key);
    root.replaceChildren();
  }};
}
