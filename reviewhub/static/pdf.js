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
  root.innerHTML = '<nav><button aria-label="上一页">‹</button><input type="number" min="1" aria-label="页码"> / <span>…</span><button aria-label="下一页">›</button><button aria-label="缩小">−</button><button aria-label="放大">+</button><button id="pdfUpdate">上传新版</button></nav><div class="pdfScroll"></div>';
  const [prev,next,minus,plus,revise] = root.querySelectorAll('button');
  const input = root.querySelector('input'), scroll = root.lastElementChild;
  const {size,chunk} = doc.pdf;
  const controller = new AbortController();
  function labels() {
    for (const [control,id] of [[prev,'pdfPrevious'],[next,'pdfNext'],[input,'pdfPage'],[minus,'pdfOut'],[plus,'pdfIn']])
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
  let number=1, zoom=1, generation=0, layer, comments=doc.comments, rendering;
  const locate = a => {
    const [kind,page,pos] = (a?.blockId || '').split(':');
    if (!layer || kind!=='pdf' || +page!==number || !a.exact || !/^\d+$/.test(pos)) return;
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
    comments=items;
    if (!CSS.highlights || !layer) return;
    const saved = new Highlight();
    for (const item of items) {
      const r = locate(item.anchor);
      if (r) saved.add(r);
    }
    CSS.highlights.set('pdfSaved',saved);
  }
  function focus(a) {
    const r=locate(a);
    if (!r) return toast(tr('unmatched'));
    r.startContainer.parentElement.scrollIntoView({block:'center',inline:'nearest'});
    if (CSS.highlights) CSS.highlights.set('pdfFocus',new Highlight(r));
  }
  async function show(n,anchor) {
    const current=++generation;
    rendering?.cancel();
    layer=null;
    CSS.highlights?.delete('pdfFocus');
    scroll.textContent=tr('pdfLoad');
    try {
      const pdf=await task.promise;
      if (current!==generation) return;
      number=Math.max(1,Math.min(pdf.numPages,Math.floor(n)||1));
      input.value=number;
      input.max=root.querySelector('nav span').textContent=pdf.numPages;
      prev.disabled=number===1;
      next.disabled=number===pdf.numPages;
      const page=await pdf.getPage(number);
      if (current!==generation) return;
      const scale=Math.min(4,Math.max(.05,(scroll.clientWidth-18)*zoom/page.getViewport({scale:1}).width));
      const viewport=page.getViewport({scale});
      const box=document.createElement('div'), canvas=document.createElement('canvas'), text=document.createElement('div');
      box.className='pdfPage';
      box.style.width=viewport.width+'px';
      box.style.height=viewport.height+'px';
      box.style.setProperty('--total-scale-factor',scale*page.userUnit);
      text.className='textLayer';
      const ratio=Math.min(devicePixelRatio,Math.sqrt(12000000/(viewport.width*viewport.height)),8192/Math.max(viewport.width,viewport.height));
      canvas.width=Math.ceil(viewport.width*ratio);
      canvas.height=Math.ceil(viewport.height*ratio);
      box.append(canvas,text);
      scroll.replaceChildren(box);
      scroll.scrollTo(0,0);
      rendering=page.render({canvas,viewport,transform:[ratio,0,0,ratio,0,0]});
      await Promise.all([rendering.promise,new TextLayer({container:text,viewport,textContentSource:page.streamTextContent()}).render()]);
      if (current!==generation) return;
      layer=text;
      mark(comments);
      if (anchor) focus(anchor);
      page.cleanup();
    } catch (err) {
      if (current===generation) { scroll.textContent=tr('pdfFailure'); console.error(err); }
    }
  }
  document.addEventListener('selectionchange',()=>{
    const s=getSelection();
    if (!layer || !s.rangeCount || s.isCollapsed) return;
    const r=s.getRangeAt(0);
    if (!layer.contains(r.commonAncestorContainer)) return;
    const exact=r.toString();
    if (!exact.trim() || exact.length>65536) return;
    const before=new Range();
    before.selectNodeContents(layer);
    before.setEnd(r.startContainer,r.startOffset);
    select({exact,blockId:'pdf:'+number+':'+before.toString().length});
  },{signal:controller.signal});
  input.onchange=()=>show(+input.value);
  input.onkeydown=e=>{if(e.key==='Enter') input.blur();};
  prev.onclick=()=>show(number-1);
  next.onclick=()=>show(number+1);
  minus.onclick=()=>{zoom=Math.max(.5,zoom/1.25);show(number);};
  plus.onclick=()=>{zoom=Math.min(4,zoom*1.25);show(number);};
  revise.onclick=update;
  show(1);
  return {mark,jump:a=>show(+a.blockId.split(':')[1],a),close(){
    generation++;
    controller.abort();
    rendering?.cancel();
    task.destroy();
    CSS.highlights?.delete('pdfSaved');
    CSS.highlights?.delete('pdfFocus');
    root.replaceChildren();
  }};
}
