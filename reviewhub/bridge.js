(() => {
  "use strict";
  document.addEventListener('click', event => {
    if (event.isTrusted && event.target.closest('button[data-skill]'))
      parent.postMessage({type:'skillDownload'}, '*');
    const button = event.target.closest('button[data-download]');
    if (button && event.isTrusted)
      parent.postMessage({type:'download', index:Number(button.dataset.download)}, '*');
  });
  addEventListener('message', event => {
    if (event.source !== parent || event.data?.type !== 'image' || !Number.isInteger(event.data.index)) return;
    const url = URL.createObjectURL(event.data.blob);
    for (const img of document.querySelectorAll('img[data-image="' + event.data.index + '"]'))
      img.src = url;
  });
  let timer;
  function dismiss() {
    clearTimeout(timer);
    parent.postMessage({type:"dismissSelection"}, "*");
  }
  addEventListener("scroll", dismiss, true);
  addEventListener("keydown", e => { if (e.key === "Escape") dismiss(); });
  document.addEventListener("pointerdown", dismiss);
  function report() {
    const selection = getSelection();
    if (!selection?.rangeCount || selection.isCollapsed) return;
    const range = selection.getRangeAt(0);
    const exact = range.toString();
    if (!exact.trim() || exact.length > 65536) return;
    const node = range.commonAncestorContainer;
    const el = node.nodeType === 1 ? node : node.parentElement;
    const blockId = el?.closest("[data-block-id]")?.dataset.blockId || "";
    const left = document.createRange();
    left.selectNodeContents(document.body);
    left.setEnd(range.startContainer, range.startOffset);
    const right = document.createRange();
    right.selectNodeContents(document.body);
    right.setStart(range.endContainer, range.endOffset);
    // Avoid tearing surrogate pairs at a context boundary.
    const prefix = left.toString().slice(-64).replace(/^[\uDC00-\uDFFF]/, "");
    const suffix = right.toString().slice(0, 64).replace(/[\uD800-\uDBFF]$/, "");
    const {left:x,top,bottom,width} = range.getBoundingClientRect();
    parent.postMessage({type:"selection", rect:{left:x,top,bottom,width}, anchor:{exact, prefix, suffix, blockId}}, "*");
  }
  document.addEventListener("selectionchange", () => {
    dismiss();
    timer = setTimeout(report, 160);
  });

  // Text offsets and DOM ranges refer to the immutable reading copy.
  let indexed, legacy, marks = [];
  function index(omitMath = false) {
    const nodes = [], iter = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let start = 0, node;
    while ((node = iter.nextNode())) {
      if (omitMath && node.parentElement.closest("math")) continue;
      if (node.length) nodes.push({start,node});
      start += node.length;
    }
    const text = omitMath ? nodes.map(item => item.node.data).join("") : document.body.textContent;
    return {nodes,text};
  }
  function boundary(nodes, pos) {
    let low = 0, high = nodes.length;
    while (low + 1 < high) {
      const mid = (low + high) >>> 1;
      if (nodes[mid].start <= pos) low = mid;
      else high = mid;
    }
    return nodes[low];
  }
  function locate({exact,prefix="",suffix="",blockId=""}) {
    if (!exact || typeof exact !== "string") return;
    indexed ??= index();
    const query = prefix + exact + suffix;
    let i = indexed.text.indexOf(query);
    // Older reading copies omitted math from both the quote and its context.
    const omitMath = i < 0 && document.querySelector("math") !== null;
    const {text,nodes} = omitMath ? (legacy ??= index(true)) : indexed;
    if (omitMath) i = text.indexOf(query);
    if (i < 0 || text.indexOf(query,i+1) !== -1) return;
    const start = i + prefix.length, end = start + exact.length;
    const a = boundary(nodes,start), b = boundary(nodes,end-1);
    if (!a || !b) return;
    const range = document.createRange();
    range.setStart(a.node,start-a.start);
    range.setEnd(b.node,end-b.start);
    // A legacy range can now contain formulas between its endpoints.
    if (!omitMath && range.toString() !== exact) return;
    if (blockId) {
      let target = a.node.parentElement;
      while (target && target.dataset.blockId !== blockId) target = target.parentElement;
      if (!target) return;
    }
    return range;
  }
  const highlight = Boolean(window.Highlight && CSS.highlights);
  addEventListener("message", e => {
    if (e.source !== parent) return;
    if (e.data?.type === "clear") { getSelection()?.removeAllRanges(); return; }
    if (e.data?.type === "marks" && highlight && Array.isArray(e.data.items)) {
      const map = new Map();
      marks = [];
      for (const {anchor,id,strike} of e.data.items.slice(0,200)) {
        if (!anchor?.exact) continue;
        const key = JSON.stringify(anchor);
        if (!map.has(key)) map.set(key,locate(anchor));
        const r = map.get(key);
        if (r) marks.push({id,r,strike});
      }
      for (const [key, strike] of [["saved",false],["strike",true]])
        CSS.highlights.set(key,new Highlight(...marks.filter(m=>!!m.strike===strike).map(m=>m.r)));
      CSS.highlights.delete("quote");
      return;
    }
    if(e.data?.type !== "focus") return;
    const r = locate(e.data.anchor || {});
    if (!r) { parent.postMessage({type:"unmatched"}, "*"); return; }
    getSelection()?.removeAllRanges();
    const target = r.startContainer.parentElement;
    for(let p=target;p;p=p.parentElement) if(p.tagName==="DETAILS") p.open=true;
    target.scrollIntoView({block:"center"});
    if (highlight) CSS.highlights.set("quote",new Highlight(r));
    else target.animate([{background:"#ffd884"},{background:"transparent"}],3000);
  });
  document.addEventListener("click", e=>{
    if (!getSelection()?.isCollapsed) return;
    const hit = marks.find(({r}) => Array.from(r.getClientRects()).some(rect =>
      e.clientX >= rect.left && e.clientX < rect.right && e.clientY >= rect.top && e.clientY < rect.bottom));
    if(hit) parent.postMessage({type:"thread",id:hit.id},"*");
  });
})();

(() => {
  const chapters = () => Array.from(document.querySelectorAll("h2")).slice(0,100);
  document.addEventListener("DOMContentLoaded", () => {
    parent.postMessage({type:"outline",titles:chapters().map(el => el.textContent.slice(0,96))},"*");
  });
  addEventListener("message", e => {
    if(e.source !== parent) return;
    if(e.data?.type === "chapter" && Number.isInteger(e.data.index)) {
      if(e.data.index === -1) scrollTo(0,0);
      else chapters()[e.data.index]?.scrollIntoView({block:"start"});
    }
    if(e.data?.type === "size") document.documentElement.classList.toggle("large",e.data.large===true);
  });
})();
