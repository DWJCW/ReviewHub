'use strict';
const {tr,translatedError} = ReviewLocale;
const assetBase = new URL('.', document.currentScript.src);
// HTTPS is authorized by the Tailscale gateway on every request.
const direct = location.protocol === 'https:';
let activation = direct ? null : new URLSearchParams(location.hash.slice(1)).get('token');
const routeId = () => new URLSearchParams(location.search).get('doc') || '';
const routeSpace = () => routeId() ? history.state?.workspace ?? null :
  new URLSearchParams(location.search).get('workspace') || '';
let workspace = routeSpace();
const routeURL = id => location.pathname + (id ? '?doc=' + encodeURIComponent(id) :
  workspace ? '?workspace=' + encodeURIComponent(workspace) : '');
history.replaceState({workspace}, '', routeURL(routeId()));
const $ = s => document.querySelector(s);
const versions = $('#version'), panel = $('aside');
let frame = $('iframe');
const composer = $('#composer'), body = $('#body'), list = $('#threads'), record = $('#record');
const mobile = matchMedia('(max-width:850px)');

const drafts = new Map(), urls = [];
let doc, catalog, lastRead, busy = false, filter = 'all', tag = 'question', anchor = {};
let clips = [], editing, recorder, requesting = false, toastTimer, receipt, timer;
let workspaces = new Map(), managed = false, answersEnabled = false;

function el(name, text, cls) {
  const node = document.createElement(name);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
function icon(id) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg'), use = document.createElementNS(ns, 'use');
  use.setAttribute('href', '#' + id);
  svg.append(use);
  return svg;
}
function btn(label, glyph, action, cls) {
  const node = el('button', label, cls);
  node.type = 'button';
  if (glyph) node.prepend(icon(glyph));
  node.onclick = action;
  return node;
}
function toast(message) {
  clearTimeout(toastTimer);
  $('#toast').textContent = message;
  $('#toast').hidden = false;
  toastTimer = setTimeout(() => $('#toast').hidden = true, 3500);
}
function view(selector) {
  for (const node of document.querySelectorAll('.center,main,#library')) node.hidden = node !== $(selector);
  document.body.classList.toggle('reading', selector === 'main');
  $('#fontBtn').hidden = $('#panelBtn').hidden = selector !== 'main';
  $('#actions').hidden = !['main','#library'].includes(selector);
  $('#home').disabled = $('#actions').hidden;
  $('#versionPick').hidden = $('#articleTitle').hidden = $('#export').hidden = selector !== 'main';
  $('#articleSpace').hidden = selector !== 'main';
  $('#reload').title = selector === 'main' ? tr('refreshReader') : tr('refreshLibrary');
  $('#reload').setAttribute('aria-label', $('#reload').title);
}
function login(message = '') {
  if ($('#workspaceDialog').open) $('#workspaceDialog').close();
  view('#auth');
  catalog = undefined;
  workspaces.clear();
  $('#workspaceList').replaceChildren();
  $('#libraryTitle').textContent = tr('library');
  $('#spaceId').textContent = '';
  lastRead = null;
  $('#lastTitle').textContent = $('#lastVersion').textContent = '';
  $('#documents').replaceChildren();
  $('#search').value = '';
  $('#libraryCount').textContent = '';
  $('#pendingFilter').setAttribute('aria-pressed','false');
  document.title = tr('appTitle');
  $('#token').value = '';
  $('#authError').textContent = message;
  $('#toast').hidden = true;
  if (doc) {
    // Drop the article, drafts, blob URLs and any active microphone stream.
    stopRecording();
    window.onbeforeunload = null;
    location.reload();
  }
}
function connection(remote) {
  remote = direct || remote;
  $('#connection').textContent = remote ? tr('private') : location.port==='18876' ? tr('server') : tr('local');
  $('.private').classList.toggle('remote', !!remote);
  $('.private').hidden = false;
}
if (direct) {
  $('#logout').remove();
  $('#login').remove();
  $('#connectionInfo').hidden = false;
  $('#installAgent').hidden = false;
  $('#connectionInfo').onclick = () => $('#connectionDialog').showModal();
  $('#closeConnection').onclick = () => $('#connectionDialog').close();
}
async function loadPDFModule() {
  try { return await import(new URL('pdf.js',assetBase)); }
  catch { throw new Error(tr('pdfRefreshPage')); }
}

class LoginRequired extends Error {
  constructor() { super(); this.status=401; }
}
class GatewayError extends Error {
  constructor(status) {
    const reason = {
      401: tr('deniedIdentity'),
      403: tr('deniedAccess')
    };
    super(reason[status] || (status ? tr('serviceUnavailable') :
      tr('offline')));
    this.status = status;
  }
}
async function api(path, data, {binary = false, code, signal, range} = {}) {
  const headers = {};
  if (range) headers.Range = 'bytes=' + range.start + '-' + (range.end-1);
  if (direct && (path === 'session' || path === 'logout')) throw new Error(tr('privateSession'));
  if (path === 'session') headers.Authorization = 'Bearer ' + code;
  const init = {headers, referrerPolicy:'same-origin', cache:'no-store', credentials:direct ? 'omit' : 'same-origin', redirect:'error', signal};
  if (data instanceof Blob) {
    init.method = "POST";
    init.body = data;
  } else if (data) {
    headers['Content-Type'] = 'application/json';
    init.method = 'POST';
    init.body = JSON.stringify(data);
  }
  let r;
  try {
    r = await fetch('/api/' + path, init);
    if (r.ok) {
      if (range) {
        // Never accept a full/encoded or mismatched representation as an
        // original PDF byte range, even if a proxy rewrites a request.
        const invalid = () => Object.assign(new Error(tr('pdfFailure')), {status:400});
        const encoding = r.headers.get('Content-Encoding');
        if (r.status!==206 || r.headers.get('Content-Range')!==
            'bytes '+range.start+'-'+(range.end-1)+'/'+range.size ||
            r.headers.get('ETag')!=='"'+range.digest+'"' ||
            (encoding && encoding!=='identity')) throw invalid();
        const body = await r.blob();
        if (body.size!==range.end-range.start) throw invalid();
        return body;
      }
      return binary ? await r.blob() : await r.json();
    }
  } catch (err) {
    if (signal?.aborted) throw signal.reason || err;
    if (err.status) throw err;
    if (direct) throw new GatewayError();
    throw new Error(tr('noConnection'));
  }
  if (!r.ok) {
    if (direct && (r.status === 401 || r.status === 403 || r.status >= 500)) throw new GatewayError(r.status);
    if (r.status === 401) {
      login(path === 'session' ? tr('activationInvalid') : '');
      throw new LoginRequired();
    }
    const error = new Error(translatedError((await r.json().catch(() => ({}))).error) || tr('requestFailed',{status:r.status}));
    error.status = r.status;
    throw error;
  }
}
const path = id => 'docs/' + encodeURIComponent(id);
function pressed(attr, value) {
  document.querySelectorAll('[data-' + attr + ']').forEach(node =>
    node.setAttribute('aria-pressed', String(node.dataset[attr] === value)));
}
const main = $('main'), outline = $('#outline'), toc = $('#chapters');
const tocButton = $('#tocBtn'), commentsTab = $('#commentsTab');
function showOutline(open) {
  toc.hidden = !open;
  tocButton.setAttribute('aria-expanded', String(open));
  if (open && pdfReader) pdfBookmarks(pdfReader);
  layoutPanels();
}
function showComments(open) {
  main.classList.toggle('focus', !open);
  $('#panelBtn').setAttribute('aria-pressed', String(!open));
  if (!mobile.matches) $('#toggle').setAttribute('aria-expanded', String(open));
  layoutPanels();
}
function drawer(open) {
  if (mobile.matches && open) showOutline(false);
  panel.classList.toggle('expanded', open && mobile.matches);
  $('#toggle').setAttribute('aria-expanded', String(mobile.matches ? open : !main.classList.contains('focus')));
}
tocButton.onclick = () => showOutline(toc.hidden);
$('#panelBtn').onclick = () => showComments(main.classList.contains('focus'));
commentsTab.onclick = () => { showComments(true); $('#toggle').focus(); };
$('#toggle').onclick = () => {
  if (mobile.matches) drawer(!panel.classList.contains('expanded'));
  else { showComments(false); commentsTab.focus(); }
};
$('#close').onclick = () => drawer(false);
$('#compose').onclick = () => { drawer(true); body.focus(); };
mobile.addEventListener('change', () => { drawer(false); showOutline(false); });

// Keep preferred widths separate from the limits imposed by a smaller window.
function resizablePanel(element, min, direction, collapse) {
  const handle = element.querySelector('.splitter');
  const key = 'reviewhub-width-' + element.id;
  let preferred;
  try {
    const saved = Number(localStorage.getItem(key));
    if (Number.isFinite(saved) && saved >= min) preferred = saved;
  } catch {}
  let start, max;
  function size(width) {
    element.style.setProperty('--width', width+'px');
    handle.setAttribute('aria-valuenow',width);
  }
  const clamp = width => Math.max(min,Math.min(max,width));
  function fit(fallback, limit) {
    max = limit;
    handle.setAttribute('aria-valuemin',min);
    handle.setAttribute('aria-valuemax',max);
    size(clamp(preferred || fallback));
  }
  function commit(width) {
    if (width < min/2) return collapse();
    preferred = clamp(width);
    try { localStorage.setItem(key,preferred); } catch {}
    layoutPanels();
  }
  const dragged = e => Math.round(start.width + direction*(e.clientX-start.x));
  handle.onpointerdown = e => {
    if (e.button !== 0 || start) return;
    handle.setPointerCapture(e.pointerId);
    start = {id:e.pointerId,x:e.clientX,width:element.offsetWidth};
    handle.classList.add('dragging');
  };
  handle.onpointermove = e => {
    if (start?.id !== e.pointerId) return;
    const width = dragged(e);
    size(clamp(width));
    // Slide the panel offscreen below its usable width without squeezing the controls.
    element.style.setProperty('--slide', Math.min(0,Math.max(0,width)-min)+'px');
    element.classList.toggle('collapsing',width < min/2);
  };
  handle.onlostpointercapture = handle.onpointerup = e => {
    if (start?.id !== e.pointerId) return;
    const width = dragged(e);
    const moved = width !== start.width;
    start = null;
    element.style.removeProperty('--slide');
    handle.classList.remove('dragging');
    element.classList.remove('collapsing');
    if (e.type === 'pointerup' && moved) commit(width);
    else layoutPanels();
  };
  handle.onkeydown = e => {
    if (!['ArrowLeft','ArrowRight','Enter'].includes(e.key)) return;
    e.preventDefault();
    if (e.key === 'Enter') return collapse();
    commit(element.offsetWidth + direction*(e.key === 'ArrowLeft' ? -16 : 16));
  };
  return {fit,min,get preferred() { return preferred; }};
}
const left = resizablePanel(outline,200,1, () => { showOutline(false); tocButton.focus(); });
const right = resizablePanel(panel,300,-1, () => { showComments(false); commentsTab.focus(); });
function layoutPanels() {
  if (mobile.matches) {
    left.fit(310,innerWidth-36);
    return;
  }
  // Leave space for the article even with both sides open.
  const available = innerWidth - Math.min(460, Math.floor(innerWidth*.34));
  const tab = 40;
  const defaultWidth = Math.max(362,Math.min(454,Math.round(innerWidth*.3)));
  const comments = main.classList.contains('focus') ? tab :
    Math.min(available-(toc.hidden ? tab : left.min),right.preferred || defaultWidth);
  const contents = toc.hidden ? tab : Math.min(available-comments,left.preferred || 280);
  right.fit(defaultWidth,available-contents);
  left.fit(280,available-comments);
}
window.addEventListener('resize',layoutPanels);
layoutPanels();
drawer(false);
function pickQuote(value) {
  anchor = value;
  if (!value.exact) frame.contentWindow?.postMessage({type:"clear"}, "*");
  $('.quoteBox').hidden = !value.exact;
  $('#quote').textContent = value.exact || '';
  $('#scope').textContent = value.exact ? tr('selection') : tr('whole');
  $('#compose span').textContent = value.exact ? tr('commentSelection') : tr('write');
}
const selectionTools = $('#selectionTools');
const tagIcons = {question:'question',discuss:'note',edit:'pen',delete:'strike'};
let pendingSelection, deletionReceipt;
function dismissSelection() {
  selectionTools.hidden = true;
  pendingSelection = null;
}
function offerSelection(value, rect) {
  dismissSelection();
  if (busy || !value || !rect) return;
  const {left,top,bottom,width} = rect;
  if (![left,top,bottom,width].every(Number.isFinite)) return;
  const bounds = (doc.pdf ? $('.pdfScroll') : frame).getBoundingClientRect();
  const y = doc.pdf ? 0 : bounds.top;
  if (bottom+y < bounds.top || top+y > bounds.bottom) return;
  if (mobile.matches) showOutline(false);
  pendingSelection = value;
  selectionTools.hidden = false;
  const w = selectionTools.offsetWidth, h = selectionTools.offsetHeight;
  // Native touch menus can appear above or below the selection. Keep the
  // actions at the farther edge of the reader, clear of its navigation bars.
  const dock = mobile.matches || matchMedia('(pointer: coarse)').matches;
  const x = dock ? bounds.left+bounds.width/2 : left+width/2+(doc.pdf ? 0 : bounds.left);
  selectionTools.style.left = Math.max(8,Math.min(innerWidth-w-8,x-w/2))+'px';
  const above = top+y-bounds.top, below = bounds.bottom-(bottom+y);
  const position = dock
    ? (above > below ? bounds.top+8 : bounds.bottom-h-8)
    : (above >= h+8 ? top+y-h-8 : bottom+y+8);
  selectionTools.style.top = Math.max(bounds.top,Math.min(bounds.bottom-h-4,position))+'px';
}
function chooseAction(action) {
  const value = pendingSelection;
  if (!value || busy) return;
  dismissSelection();
  if (doc.pdf) getSelection()?.removeAllRanges();
  else frame.contentWindow.postMessage({type:'clear'},'*');
  if (action === 'delete') {
    // A quick deletion must never submit or clear an unrelated draft.
    const fingerprint = JSON.stringify([doc.id,doc.version,value]);
    if (deletionReceipt?.fingerprint !== fingerprint)
      deletionReceipt = {fingerprint,id:uuid()};
    return mutate('comments',{anchor:value,tag:action,body:'',request_id:deletionReceipt.id},
      () => { deletionReceipt = null; });
  }
  pickQuote(value);
  pressed('tag',tag=action);
  showComments(true);
  drawer(true);
  body.focus();
}
function labelTools() {
  selectionTools.replaceChildren(...Object.entries(tagIcons).map(([action,glyph]) => {
    const button = btn(tr(action),glyph,()=>chooseAction(action));
    button.dataset.action = action;
    return button;
  }));
}
labelTools();
selectionTools.onmousedown = e => e.preventDefault();
document.addEventListener('pointerdown',e => {
  if (!selectionTools.contains(e.target)) dismissSelection();
});
document.addEventListener('keydown',e => { if (e.key==='Escape') dismissSelection(); });
window.addEventListener('resize',dismissSelection);
async function pdfBookmarks(reader) {
  const content = el('div',tr('pdfLoad'),'bookmarkInfo');
  toc.replaceChildren(articleWorkspace(),content);
  try {
    const entries = await reader.bookmarks();
    if (!content.isConnected || !entries.length) {
      content.textContent = tr('noBookmarks');
      return;
    }
    const buttons = entries.map(({title,depth,dest}) => {
      const button = btn(title,null,()=>{
        if (mobile.matches) showOutline(false);
        reader.goTo(dest);
      });
      button.style.paddingLeft = 11+Math.min(depth,6)*14+'px';
      button.disabled = !dest;
      return button;
    });
    content.replaceWith(...buttons);
  } catch { content.textContent = tr('bookmarkError'); }
}
document.addEventListener('pointerdown', e => {
  if (mobile.matches && !toc.hidden && !outline.contains(e.target)) showOutline(false);
});
document.addEventListener('keydown', e => { if(e.key === 'Escape') showOutline(false); });
$('#fontBtn').onclick = function () {
  const large = this.getAttribute('aria-pressed') !== 'true';
  this.setAttribute('aria-pressed', String(large));
  this.title = large ? tr('normal') : tr('larger');
  this.setAttribute('aria-label',this.title);
  frame.contentWindow.postMessage({type:'size',large}, '*');
};
function jump(value, item) {
  for (const other of list.children) other.classList.toggle('selected',item === other);
  drawer(false);
  if (doc?.pdf) return pdfReader?.jump(value);
  frame.contentWindow.postMessage({type:'focus',anchor:value}, '*');
}
window.addEventListener('message', e => {
  if (!doc || doc.pdf || e.source !== frame.contentWindow || e.origin !== 'null') return;
  if (direct && e.data?.type === 'skillDownload') {
    const link = document.createElement('a');
    link.href = '/install/reviewhub-skill.zip';
    link.download = 'reviewhub-skill.zip';
    link.click();
    return;
  }
  if (e.data?.type === 'download' && Number.isInteger(e.data.index)) {
    const file = doc.files?.[e.data.index];
    if (!file?.path.startsWith('attachments/')) return;
    const link = document.createElement('a');
    link.href = "/api/" + fileURL(doc,file);
    link.download = file.path.split('/').pop();
    link.click();
    return;
  }
  if (e.data?.type === 'thread' && !busy && doc?.comments.some(c=>c.id===e.data.id)) {
    showComments(true);
    filter='all';
    render();
    drawer(true);
    const target = Array.from(list.children).find(t=>t.dataset.id===e.data.id);
    target?.classList.add('selected');
    target?.scrollIntoView({block:'nearest'});
    return;
  }
  if (e.data?.type === 'outline' && Array.isArray(e.data.titles)) {
    frame.contentWindow.postMessage({type:'size',large:$('#fontBtn').getAttribute('aria-pressed')==='true'}, '*');
    loadImages(doc, frame);
    markQuotes();
    toc.replaceChildren(articleWorkspace());
    [tr('backToTop'),...e.data.titles.slice(0,100)].forEach((label,n)=>{
      if(typeof label !== 'string') return;
      const action = btn(label.slice(0,96),null,()=>{
        if (mobile.matches) showOutline(false);
        frame.contentWindow.postMessage({type:'chapter',index:n-1},'*');
      });
      action.prepend(el('span',n ? String(n).padStart(2,'0') : '↑'));
      toc.append(action);
    });
    return;
  }
  if (e.data?.type === 'unmatched') return toast(tr('unmatched'));
  if (e.data?.type === 'dismissSelection') return dismissSelection();
  if (e.data?.type !== 'selection' || busy) return;
  const source = e.data.anchor;
  if (typeof source?.exact !== 'string' || !source.exact.trim()) return;
  const value = {};
  for (const [field, max] of Object.entries({exact:65536,prefix:4096,suffix:4096,blockId:1024})) {
    const s = source[field] ?? '';
    if (typeof s !== 'string' || s.length > max || s.includes('\0')) return;
    value[field] = s;
  }
  offerSelection(value,e.data.rect);
});
$('#quote').onclick = () => jump(anchor);
$('#clear').onclick = () => pickQuote({});
for (const b of document.querySelectorAll('[data-tag]')) b.onclick = () => pressed('tag', tag = b.dataset.tag);
for (const b of document.querySelectorAll('[data-filter]')) b.onclick = () => {
  filter = b.dataset.filter;
  render(true);
};
function changed() {
  return editing || body.value || clips.length || recorder || requesting || [...drafts.values()].some(d => d.body);
}
window.onbeforeunload = e => { if (changed()) { e.preventDefault(); e.returnValue = ''; } };
if (!direct) $('#logout').onclick = async () => {
  if (busy) return;
  if (changed() && !confirm(tr('confirmLock'))) return;
  lock(true);
  try {
    await api('logout', {});
    login();
  } catch (err) {
    if (!(err instanceof LoginRequired)) toast(tr('logoutFailed'));
  } finally { lock(false); }
};
function lock(state) {
  busy = state;
  if (state) dismissSelection();
  for (const selector of ['header','main','#library','#auth','#networkIssue','#editDialog']) $(selector).inert = state;
}
function pickers() {
  $('#articleTitle').textContent = $('#articleTitle').title = doc.title;
  const space = spaceFor(doc);
  $('#articleSpace').textContent = space.name;
  $('#articleSpace').title = space.name + ' · ' + space.id;
  const meta = toc.querySelector('.chapterSpace');
  if (meta) meta.replaceWith(articleWorkspace());
  versions.replaceChildren(...[...doc.versions].reverse().map(n => new Option('v' + n, n)));
  versions.value = doc.version;
  versions.title = tr('latest',{n:Math.max(...doc.versions)});
  document.title = doc.title + ' · ReviewHub';
}
function spaceFor(d) {
  const id = d.workspace || 'default';
  return workspaces.get(id) || {id,name:id === 'default' ? tr('defaultSpace') : id};
}
function articleWorkspace() {
  const space = spaceFor(doc);
  const info = el('div',null,'chapterSpace');
  info.append(el('small',tr('ownerSpace')),el('strong',space.name),el('code',space.id));
  return info;
}
async function fetchLibrary() {
  const data = await api('docs');
  connection(data.remote);
  catalog = data.documents;
  answersEnabled = data.answers === true;
  voiceEnabled = data.voice_previews === true;
  managed = Array.isArray(data.workspaces) && data.workspaces.length > 0;
  const spaces = managed ? data.workspaces :
    [{id:'default',name:tr('defaultSpace'),doc_count:catalog.length,open_count:catalog.reduce((n,d)=>n+d.open_count,0)}];
  workspaces = new Map(spaces.map(space => [space.id,space]));
}
const workspaceDialog = $('#workspaceDialog'), spaceMenu = $('#workspaceMenu');
const workspaceName = $('#workspaceName'), workspaceSlug = $('#workspaceSlug'), moveTarget = $('#moveTarget');
function toggleWorkspace(expanded) {
  $('#workspaceToggle').setAttribute('aria-expanded',String(expanded));
  spaceMenu.classList.toggle('expanded',expanded);
}
$('#workspaceToggle').onclick = () => toggleWorkspace(!spaceMenu.classList.contains('expanded'));
$('#workspaceNav').addEventListener('keydown', e => {
  if (e.key === 'Escape') { toggleWorkspace(false); $('#workspaceToggle').focus(); }
});
function workspaceButton(space) {
  const item = btn('',space.id ? 'folderIcon' : 'book',() => selectSpace(space.id),'workspaceItem');
  item.dataset.id = space.id;
  item.setAttribute('aria-pressed',String(space.id === workspace));
  item.title = space.name + (space.id ? ' · ' + space.id : '') + ' · ' + counted('pending',space.open_count);
  item.append(el('span',space.name),el('small',String(space.doc_count)));
  return item;
}
function selectSpace(id) {
  workspace = id;
  toggleWorkspace(false);
  drawLibrary();
  $('#library').scrollTop = 0;
  syncRoute();
}
function drawSpaces() {
  const all = {id:'',name:tr('allDocs'),doc_count:catalog?.length || 0,
    open_count:catalog?.reduce((n,d)=>n+d.open_count,0) || 0};
  $('#workspaceList').replaceChildren(...[all,...workspaces.values()].map(workspaceButton));
  const active = workspaces.get(workspace);
  $('#newWorkspace').hidden = !managed;
  $('#renameWorkspace').hidden = !managed;
  $('#uploadPdf').hidden = !active;
  $('#spaceMeta').hidden = !active;
  $('#spaceId').textContent = active?.id || '';
  $('#libraryTitle').textContent = active?.name || tr('library');
  $('.libraryHead').classList.toggle('longName', $('#libraryTitle').textContent.length > 14);
  document.title = $('#libraryTitle').textContent + ' · ReviewHub';
}
function editWorkspace(action, source) {
  const move = action === 'move', create = action === 'create';
  const space = move ? spaceFor(source) : workspaces.get(workspace);
  $('#workspaceTitle').textContent = move ? tr('moveDocument') : create ? tr('newSpace') : tr('renameSpace');
  $('#workspaceSave').textContent = move ? tr('move') : create ? tr('create') : tr('save');
  $('#workspaceHint').textContent = move ?
    tr('moveHint',{title:source.title,space:space.name}) :
    create ? tr('createHint') :
    tr('renameHint');
  $('#workspaceError').textContent = '';
  $('#workspaceNameField').hidden = workspaceName.disabled = move;
  workspaceName.value = action === 'rename' ? space.name : '';
  $('#workspaceSlugField').hidden = workspaceSlug.disabled = !create;
  workspaceSlug.value = '';
  $('#moveField').hidden = moveTarget.disabled = !move;
  if (move) {
    const targets = [...workspaces.values()].filter(w => w.id !== space.id);
    moveTarget.replaceChildren(...targets.map(w => new Option(w.name + ' · ' + w.id,w.id)));
  }
  $('#workspaceForm').onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const name = workspaceName.value.trim(), slug = workspaceSlug.value.trim();
    if (!move && !name) {
      $('#workspaceError').textContent = tr('enterName');
      workspaceName.focus();
      return;
    }
    if (create && slug && !/^[a-z0-9][a-z0-9_-]{0,47}$/.test(slug)) {
      $('#workspaceError').textContent = tr('slugFormat');
      workspaceSlug.focus();
      return;
    }
    const endpoint = move ? path(source.id) + '/move' : 'workspaces/' + action;
    const data = move ? {workspace:moveTarget.value,from_workspace:space.id} :
      create ? (slug ? {name,workspace:slug} : {name}) : {workspace:space.id,name};
    lock(true);
    $('#workspaceForm').inert = true;
    let saved = false;
    try {
      const result = await api(endpoint,data);
      saved = true;
      await fetchLibrary();
      if (create) { search.value = ''; pending.setAttribute('aria-pressed','false'); }
      selectSpace(create ? result.id : workspace);
      workspaceDialog.close();
      toast(create ? tr('created') : move ? tr('moved',{name:workspaces.get(data.workspace).name}) : tr('renamed'));
    } catch (err) {
      if (err instanceof LoginRequired) return;
      if (saved) {
        workspaceDialog.close();
        toast(tr('savedRefresh'));
      } else $('#workspaceError').textContent = err.message;
    } finally {
      $('#workspaceForm').inert = false;
      lock(false);
    }
  };
  workspaceDialog.showModal();
  (move ? moveTarget : workspaceName).focus();
  if (!move) workspaceName.select();
}
$('#newWorkspace').onclick = () => editWorkspace('create');
$('#renameWorkspace').onclick = () => editWorkspace('rename');
$('#workspaceCancel').onclick = () => workspaceDialog.close();
workspaceDialog.oncancel = e => { if (busy) e.preventDefault(); };
workspaceDialog.onclose = () => {
  $('#workspaceForm').onsubmit = null;
  workspaceName.value = workspaceSlug.value = $('#workspaceHint').textContent = '';
  moveTarget.replaceChildren();
};
const search = $('#search'), pending = $('#pendingFilter');
function counted(base,n) { return tr(base + (n === 1 ? 'One' : 'Many'),{n}); }
const formatUpdated = () => new Intl.DateTimeFormat(ReviewLocale.lang, {year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
let updated = formatUpdated();
function documentRow(d) {
  const row = btn('',null,() => load(d.id),'docRow');
  row.dataset.id = d.id;
  const title = el('span',null,'docName'), emblem = el('span',null,'docIcon');
  emblem.append(icon('docIcon'));
  const text = el('span');
  text.append(el('strong',d.title), el('small',workspace ? d.id : spaceFor(d).name + '  ·  ' + d.id));
  title.append(emblem,text);
  const badge = el('span',d.open_count ? tr('openBadge',{n:d.open_count}) : tr('noneOpen'),d.open_count ? 'unread' : 'quiet');
  const time = el('time',updated.format(new Date(d.updated_at)));
  time.dateTime = d.updated_at;
  row.append(title,el('span','v' + d.version,'latest'),badge,time,icon('nextIcon'));
  const entry = el('div',null,'docEntry');
  entry.append(row);
  if (managed && workspaces.size > 1) {
    const move = btn(tr('move'),'moveIcon',() => editWorkspace('move',d),'moveDoc');
    move.dataset.id = d.id;
    move.title = tr('moveTitle',{title:d.title});
    move.setAttribute('aria-label', move.title);
    entry.append(move);
  }
  return entry;
}
function drawLibrary(error = '') {
  drawSpaces();
  const query = search.value.trim().toLowerCase();
  const onlyPending = pending.getAttribute('aria-pressed') === 'true';
  const all = (catalog || []).filter(d => !workspace || spaceFor(d).id === workspace);
  const found = all.filter(d => (!onlyPending || d.open_count) && (d.title + ' ' + d.id).toLowerCase().includes(query));
  const total = all.reduce((sum,d) => sum + d.open_count,0);
  $('#resume').hidden = !!query || onlyPending || !lastRead ||
    !all.some(d => d.id === lastRead.id && d.version >= lastRead.version);
  $('#libraryCount').textContent = error ? '' : query || onlyPending ?
    tr('found',{n:found.length,total:all.length}) :
    tr('stats',{docs:counted('documents',all.length),comments:counted('pending',total)});
  $('#documents').replaceChildren(...found.map(documentRow));
  $('#empty').hidden = !!found.length;
  $('.docLabels').hidden = !found.length;
  $('#emptyTitle').textContent = error ? tr('libraryError') : all.length ? tr('noResults') : tr('noDocs');
  $('#emptyText').textContent = error || (all.length ? tr('changeSearch') :
    workspace && catalog?.length ? tr('moveHere') :
      tr('publishFirst'));
  $('#retry').textContent = !all.length && workspace && catalog?.length ? tr('viewAll') : all.length ? tr('resetFilters') : tr('refresh');
}
function searchLibrary() {
  drawLibrary();
  $('#library').scrollTop = 0;
}
search.oninput = searchLibrary;
$('#resume').onclick = () => load(lastRead.id,lastRead.version);
pending.onclick = () => {
  pending.setAttribute('aria-pressed', String(pending.getAttribute('aria-pressed') !== 'true'));
  searchLibrary();
};
$('#retry').onclick = () => {
  if (!catalog?.length) return load();
  search.value = '';
  pending.setAttribute('aria-pressed','false');
  if (workspace && !catalog.some(d => spaceFor(d).id === workspace)) return selectSpace('');
  searchLibrary();
};
function fileURL(article,file) {
  return 'docs/'+article.id+'/files/'+article.version+'/'+file.digest;
}

async function loadImages(article, target) {
  for (const [index,file] of (article.files || []).entries()) {
    if (!file.path.startsWith('assets/')) continue;
    if (frame !== target) return;
    try {
      const blob = await api(fileURL(article,file), null, {binary:true});
      if (frame === target) target.contentWindow.postMessage({type:'image',index,blob}, '*');
    } catch {
      if (frame === target) toast(file.path+' ⚠');
    }
  }
}

// A newly mounted iframe avoids adding a hidden history entry for each revision.
function mountFrame(html) {
  showOutline(false);
  toc.replaceChildren();
  deletionReceipt = null;
  pdfReader?.close();
  pdfReader = null;
  $('#pdfView').hidden = true;
  const next = frame.cloneNode(false);
  next.hidden = false;
  next.srcdoc = html;
  frame.replaceWith(next);
  frame = next;
}
function showLibrary(error) {
  if (doc) {
    lastRead = {id:doc.id,version:doc.version};
    $('#lastTitle').textContent = doc.title;
    $('#lastVersion').textContent = 'v' + doc.version;
    $('#articleTitle').textContent = $('#articleTitle').title = '';
    versions.replaceChildren();
    versions.title = '';
    doc = null;
    resetComposer();
    drafts.clear();
    list.querySelectorAll('audio').forEach(a => a.pause());
    urls.splice(0).forEach(url => URL.revokeObjectURL(url));
    list.replaceChildren();
    mountFrame('');
    showComments(true);
  }
  view('#library');
  document.title = tr('library') + ' · ReviewHub';
  drawLibrary(error);
}
function syncRoute(id) {
  if ((id || '') !== routeId() || (!id && workspace !== routeSpace())) {
    history.pushState({workspace},'',routeURL(id));
  } else if (workspace !== history.state?.workspace) {
    history.replaceState({workspace},'',routeURL(id));
  }
}
async function load(id, version, code, selected = workspace) {
  if (busy) return;
  const refreshingLibrary = !id && !$('#library').hidden && selected === workspace;
  const switching = doc && (id !== doc.id || Number(version) !== doc.version);
  if (switching && (recorder || requesting || (changed() && !confirm(tr('confirmSwitch'))))) {
    if (recorder || requesting) toast(tr('stopFirst'));
    pickers();
    syncRoute(doc.id);
    return;
  }
  lock(true);
  try {
    if (!direct && code) {
      const result = await api('session', {}, {code});
      connection(result.remote);
      code = null;
      view('#waiting');
    }
    await fetchLibrary();
    if (!direct) $('#authError').textContent = '';
    toggleWorkspace(false);
    if (!id || !catalog.some(d => d.id === id)) {
      workspace = workspaces.has(selected) ? selected : '';
      if (id || (selected && !workspace)) {
        toast(id ? tr('documentMissing') : tr('spaceMissing'));
        history.replaceState({workspace},'',routeURL());
      } else if (refreshingLibrary) toast(tr('libraryRefreshed'));
      showLibrary();
      syncRoute();
      return;
    }
    const next = await api(path(id) + (version ? '?version=' + Number(version) : ''));
    const same = doc && !switching;
    doc = next;
    voiceResults = {};
    refreshVoice(doc);
    workspace = selected === null ? spaceFor(doc).id : workspaces.has(selected) ? selected : '';
    if (!same) {
      drafts.clear();
      resetComposer();
      drawer(false);
      filter = 'all';
      mountFrame(doc.frame);
    }
    view('main');
    if (doc.pdf) {
      frame.hidden = $('#fontBtn').hidden = true;
      $('#pdfView').hidden = false;
      if (!same || !pdfReader || pdfReader.failed()) {
        pdfReader?.close();
        pdfReader=null;
        const loadingBox=el('div',null,'pdfScroll'), loading=el('div',null,'pdfLoading');
        loading.setAttribute('role','status');
        loading.append(el('span',tr('pdfLoad')));
        loadingBox.append(loading);
        $('#pdfView').replaceChildren(loadingBox);
        try {
          const {reader} = await loadPDFModule();
          pdfReader = reader($('#pdfView'), doc, api, offerSelection,
            () => uploadPdf(doc.workspace,doc), toast, () => load(doc.id,doc.version));
        } catch {
          // A tab open during deployment may reference a retired asset URL.
          // Never serve new bytes for the old build hash; request a new shell.
          const message=el('div',null,'pdfScroll'), status=el('div',null,'pdfLoadError');
          status.setAttribute('role','alert');
          const label=el('span',tr('pdfRefreshPage')), reload=btn(tr('pdfRefreshAction'),null,()=>location.reload());
          status.append(label,reload);
          message.append(status);
          $('#pdfView').replaceChildren(message);
        }
      }
    }
    pickers();
    render(!same);
    syncRoute(doc.id);
    if (same) toast(doc.version < Math.max(...doc.versions) ? tr('updatedVersion') : tr('refreshed'));
  } catch (err) {
    if (err instanceof LoginRequired) return;
    if (err instanceof GatewayError && !doc) {
      $('#networkMessage').textContent = err.message;
      $('#networkRetry').onclick = () => load(id,version,undefined,selected);
      view('#networkIssue');
      return;
    }
    if (code) login(err instanceof TypeError ? tr('activationFailed') : err.message);
    else if (doc) { syncRoute(doc.id); pickers(); toast(err.message); }
    else if (!$('#auth').hidden) $('#authError').textContent ||= err.message;
    else {
      history.replaceState({workspace},'',routeURL());
      if (catalog) toast(tr('loadFailed'));
      showLibrary(catalog ? '' : err.message);
    }
  } finally { lock(false); }
}
$('#home').onclick = () => {
  if (doc) load();
  else $('#library').scrollTop = 0;
};
window.addEventListener('popstate', () => {
  if (!$('#auth').hidden) return;
  if (busy || editing) { syncRoute(doc?.id); return; }
  if (workspaceDialog.open) workspaceDialog.close();
  if ($('#answerDialog').open) $('#answerDialog').close();
  if (routeId() !== (doc?.id || '') || routeSpace() !== workspace)
    load(routeId(),undefined,undefined,routeSpace());
});
versions.onchange = () => load(doc.id, versions.value);
$('#reload').onclick = () => load(doc?.id,doc?.version);
if (!direct) $('#login').onsubmit = e => {
  e.preventDefault();
  const code = $('#token').value.trim();
  $('#token').value = '';
  if (!code) return login(tr('enterCode'));
  $('#authError').textContent = '';
  load(routeId(), undefined, code);
};
$('#export').onclick = async () => {
  if (busy || !doc) return;
  const {id,title,version} = doc;
  let comments;
  lock(true);
  try {
    ({comments} = await api(path(id) + '?version=' + version));
  } catch (err) {
    if (!(err instanceof LoginRequired)) toast(tr('exportFailed',{reason:err.message}));
    return;
  } finally { lock(false); }
  const link = el('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify({id,title,version,comments},null,2)], {type:'application/json'}));
  link.download = id + '-v' + version + '-comments.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  if (comments.some(c => c.audio)) toast(tr('exportedAudio'));
};
function date(s) {
  const t = new Date(s);
  const node = el('time', t.toLocaleString(ReviewLocale.lang,{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}));
  node.dateTime = s;
  node.title = t.toLocaleString(ReviewLocale.lang);
  return node;
}
const recordings = c => c.recordings ?? (c.audio ? [c.audio] : []);
function listenButton(clip, index) {
  const label = tr('listen',{size:Math.ceil(clip.size/1024)});
  const play = btn(index ? index + ' · ' + label : label,'play',() => playback(clip.id,play),'listen');
  play.dataset.clip = clip.id;
  if (index) play.dataset.number = index;
  return play;
}
async function playback(id, button) {
  button.disabled = true;
  try {
    const blob = await api('audio/' + encodeURIComponent(id), null, {binary:true});
    if (!button.isConnected) return;
    if (requesting || recorder) { button.disabled = false; return; }
    const player = el('audio');
    player.controls = true;
    player.src = URL.createObjectURL(blob);
    player.dataset.clip = id;
    player.setAttribute('aria-label',button.textContent);
    if (list.contains(button)) urls.push(player.src);
    button.replaceWith(player);
    player.play().catch(() => toast(tr('usePlayer')));
  } catch (err) {
    if (composer.contains(button)) $('#composerError').textContent = err.message;
    else if (!(err instanceof LoginRequired)) toast(err.message);
    button.disabled = false;
  }
}
function replyForm(id, draft) {
  const form = el('form'), text = el('textarea'), row = el('div',null,'row');
  text.placeholder = tr('replyPlaceholder');
  text.setAttribute('aria-label',tr('replyBody'));
  text.value = draft.body;
  text.maxLength = 16000;
  text.required = true;
  text.oninput = () => { draft.body = text.value; draft.request = null; };
  const send = el('button',tr('sendReply'),'primary');
  row.append(btn(tr('cancel'),null,() => { drafts.delete(id); render(); }),send);
  form.append(text,row);
  form.onsubmit = e => {
    e.preventDefault();
    if (!text.value.trim()) return;
    draft.request ||= uuid();
    mutate('replies',{comment_id:id,body:text.value.trim(),request_id:draft.request},() => drafts.delete(id));
  };
  return form;
}
async function copyId(id) {
  try {
    await navigator.clipboard.writeText(id);
    toast(tr('copied'));
  } catch {
    window.prompt(tr('copyManually'), id);
  }
}
function replyNode(r) {
  const reply = el('div',null,'reply');
  reply.append(el('b',r.author === 'agent' ? 'Agent' : tr('me')),date(r.created_at),el('p',r.body));
  return reply;
}

// One in-flight job per discussion. A status retry must not submit a second question.
const answerJobs = new Map(), answerDialog = $('#answerDialog');
let answerConsent = null;
const canAsk = c => direct && answersEnabled && c.status === 'open' && c.tag === 'question' &&
  c.replies.at(-1)?.author !== 'agent';
const answerKey = (d,c) => [spaceFor(d).id,d.id,d.version,c.id].join('/');
function currentQuestion(job) {
  if (!doc || doc.id !== job.id || doc.version !== job.version || spaceFor(doc).id !== job.workspace) return;
  return doc.comments.find(c => c.id === job.commentId);
}
function paintAnswer(c,item) {
  const slot = item.querySelector('.answerSlot'), message = item.querySelector('.answerMessage');
  slot.replaceChildren();
  message.textContent = '';
  slot.hidden = !canAsk(c);
  if (slot.hidden) return;
  const key = answerKey(doc,c);
  let job = answerJobs.get(key);
  if (job && !job.pending && job.turn !== c.replies.at(-1)?.id) {
    answerJobs.delete(key);
    job = null;
  }
  const label = job?.pending ? tr('thinking') : job?.done ? tr('viewAnswer') : job?.error ? tr('retry') : tr('ask');
  const button = btn(label,'spark',() => ask(c),'aiAnswer');
  button.disabled = !!job?.pending;
  button.title = job?.pending ? tr('waitingAnswer') : tr('askTooltip');
  slot.append(button);
  if (job?.error) message.textContent = translatedError(job.error);
}
function updateAnswer(job, refresh = false) {
  const c = currentQuestion(job);
  if (!c) return;
  const item = [...list.children].find(node => node.dataset.id === c.id);
  if (!item) return;
  // Keep the existing form, selection, microphone and audio controls intact.
  if (refresh) item.querySelector('.replyList').replaceChildren(...c.replies.map(replyNode));
  paintAnswer(c,item);
}
function ask(c) {
  if (!canAsk(c) || busy || !doc?.comments.includes(c)) return;
  if (answerConsent === answerKey(doc,c)) return startAnswer(c);
  $('#answerPreview').textContent = c.replies.at(-1)?.body || c.body || tr('audioQuestion');
  $('#cancelAnswer').onclick = () => answerDialog.close();
  $('#confirmAnswer').onclick = () => {
    answerDialog.close();
    if (!doc?.comments.includes(c) || !canAsk(c)) return;
    answerConsent = answerKey(doc,c);
    startAnswer(c);
  };
  answerDialog.showModal();
}
async function startAnswer(c) {
  const key = answerKey(doc,c);
  let job = answerJobs.get(key);
  if (job?.pending) return;
  if (!job || job.failed || job.turn !== c.replies.at(-1)?.id) {
    job = {id:doc.id, version:doc.version, workspace:spaceFor(doc).id, commentId:c.id,
      turn:c.replies.at(-1)?.id, requestId:uuid()};
    answerJobs.set(key,job);
  }
  job.pending = true;
  job.error = '';
  updateAnswer(job);
  const controller = new AbortController(), signal = controller.signal;
  const deadline = Date.now() + 230000;
  const timer = setTimeout(() => controller.abort(),230000);
  try {
    let result;
    if (!job.jobId) {
      result = await api(path(job.id) + '/answer', {
        version:job.version,comment_id:job.commentId,request_id:job.requestId,workspace:job.workspace
      },{signal});
    }
    while (!job.done) {
      if (result) {
        if (result.state === 'failed') {
          job.failed = true;
          throw new Error(translatedError(result.error) || tr('answerFailed'));
        }
        if (result.state === 'done') { job.done = true; break; }
        if (result.state !== 'pending' || !/^[a-f0-9]{32}$/i.test(result.job_id)) {
          throw new Error(tr('answerUnknown'));
        }
        job.jobId = result.job_id;
        await new Promise(resolve => setTimeout(resolve,Math.min(2500,deadline - Date.now())));
      }
      if (Date.now() >= deadline) { controller.abort(); throw new Error(); }
      result = await api('answers/' + job.jobId, null, {signal});
    }
    if (!currentQuestion(job)) { answerJobs.delete(key); return; }
    const latest = await api(path(job.id) + '?version=' + job.version, null, {signal});
    const target = currentQuestion(job);
    if (!target) { answerJobs.delete(key); return; }
    const fresh = latest.comments.find(comment => comment.id === job.commentId);
    if (latest.id !== job.id || latest.version !== job.version || spaceFor(latest).id !== job.workspace ||
        !fresh?.replies.some(r => r.author === 'agent')) {
      throw new Error(tr('answerRefresh'));
    }
    // Replies are append-only. Preserve a local reply acknowledged after this GET began.
    const known = new Set(fresh.replies.map(r => r.id));
    target.replies = [...fresh.replies,...target.replies.filter(r => !known.has(r.id))];
    answerJobs.delete(key);
    updateAnswer(job,true);
    toast(tr('answerAdded'));
  } catch (err) {
    job.pending = false;
    if (job.jobId && !job.done && err.status === 404) {
      job.failed = true;
      job.error = tr('answerExpired');
    } else job.error = signal.aborted ? tr('answerTimeout') :
      job.done ? tr('answerReadError') : err.message;
    updateAnswer(job);
  } finally { clearTimeout(timer); }
}
// Keep previews outside comments, replies, exports and AI answer payloads.
let voiceEnabled = false, voiceResults = {}, voiceTimer, voiceRequest;
function voicePreview(box, audio) {
  const result = voiceResults[audio.id];
  box.replaceChildren();
  if (!result?.text) {
    box.append(el('small',tr(result?.pending === false ? 'voiceUnavailable' : 'voicePending')));
    return;
  }
  const play = box.previousElementSibling;
  const secs = Math.round(result.seconds);
  const time = Math.floor(secs/60) + ':' + String(secs%60).padStart(2,'0');
  if (play?.matches('.listen')) play.lastChild.textContent =
    (play.dataset.number ? play.dataset.number + ' · ' : '') + tr('voiceDuration',{time});
  const text = el('div',result.text,'voiceText');
  const toggle = btn(tr('voiceMore'),null,() => {
    const expanded = text.classList.toggle('expanded');
    toggle.textContent = tr(expanded ? 'voiceLess' : 'voiceMore');
    toggle.setAttribute('aria-expanded',String(expanded));
  });
  toggle.setAttribute('aria-expanded','false');
  toggle.hidden = true;
  box.append(el('small',tr('voiceLabel')),text,toggle);
  const resize = new ResizeObserver(() => {
    if (!text.isConnected) return resize.disconnect();
    if (!text.classList.contains('expanded') && text.clientHeight)
      toggle.hidden = text.scrollHeight <= text.clientHeight + 1;
  });
  resize.observe(text);
}

async function refreshVoice(current, attempt = 0) {
  clearTimeout(voiceTimer);
  voiceRequest?.abort();
  if (!voiceEnabled || !current.comments.some(c => c.audio)) return;
  const controller = voiceRequest = new AbortController();
  let results = {};
  try {
    results = await api(path(current.id) + '/previews/' + current.version,null,{signal:controller.signal});
  } catch { /* A preview outage must not interrupt playback or commenting. */ }
  if (controller.signal.aborted || current !== doc) return;
  let waiting = false;
  for (const audio of current.comments.flatMap(recordings)) {
    if (voiceResults[audio.id]?.text) continue;
    const result = results[audio.id] || {pending:true};
    if (result.pending && attempt < 90) { waiting = true; continue; }
    voiceResults[audio.id] = result.pending ? {pending:false} : result;
    const box = list.querySelector('[data-voice="' + CSS.escape(audio.id) + '"]');
    if (box) voicePreview(box,audio);
  }
  if (waiting) voiceTimer = setTimeout(() => {
    if (current === doc) refreshVoice(current,attempt+1);
  },attempt < 8 ? 2000 : 5000);
}

function thread(c) {
  const item = el('article'), meta = el('div',null,'meta'), actions = el('div',null,'row');
  item.dataset.id = c.id;
  const badge = el('span', tr(c.tag), 'badge'), closed = c.status === 'resolved';
  badge.dataset.tag = c.tag;
  badge.prepend(icon(tagIcons[c.tag]));
  const picker = el('select');
  picker.setAttribute('aria-label',tr('changeTag'));
  picker.title = tr('changeTag');
  for (const value of Object.keys(tagIcons)) {
    if (value === 'delete' && !c.anchor?.exact.trim()) continue;
    picker.add(new Option(tr(value),value,false,value === c.tag));
  }
  picker.onchange = () => {
    const value = picker.value;
    picker.value = c.tag;
    if (value !== c.tag) mutate('tag',{comment_id:c.id,tag:value});
  };
  if (c.body || c.audio) badge.append(' ▾',picker);
  meta.append(badge,el('small',closed ? '✓ ' + tr('resolved') : tr('open')),date(c.created_at));
  if (c.edited_at) {
    const edited = el('small',tr('edited'),'edited');
    edited.title = date(c.edited_at).title;
    meta.insertBefore(edited,meta.lastChild);
  }
  item.append(meta);
  if (c.anchor?.exact) item.append(btn(c.anchor.exact,null,() => jump(c.anchor,item),'quote'));
  if (c.body) item.append(el('p',c.body));
  recordings(c).forEach((clip,i,all) => {
    item.append(listenButton(clip,all.length > 1 ? i+1 : 0));
    if (voiceEnabled) {
      const box = el('div',null,'voicePreview');
      box.dataset.voice = clip.id;
      item.append(box);
      voicePreview(box,clip);
    }
  });
  const replies = el('div',null,'replyList');
  replies.append(...c.replies.map(replyNode));
  item.append(replies);
  const copy = btn('ID','copy',() => copyId(c.id),'copyId');
  copy.title = tr('copyId');
  copy.setAttribute('aria-label',copy.title);
  const edit = btn('','pen',() => editComment(c),'editComment');
  edit.title = tr('editComment');
  edit.setAttribute('aria-label',edit.title);
  const remove = btn('','trash',() => {
    const warnings = [tr('confirmDelete')];
    if (c.replies.length) warnings.push(tr('deleteReplies',{n:c.replies.length}));
    if (c.audio) warnings.push(tr('deleteRecording'));
    if (!confirm(warnings.join('\n'))) return;
    mutate('delete',{comment_id:c.id,expected_edit:c.edit_id ?? 0,expected_last_reply:c.replies.at(-1)?.id ?? null},()=>{
      drafts.delete(c.id);
      answerJobs.delete(answerKey(doc,c));
    });
  },'deleteComment');
  remove.title = tr('deleteComment');
  remove.setAttribute('aria-label',remove.title);
  actions.append(copy,edit,remove,el('span',null,'answerSlot'),btn(tr('reply'),'reply',() => {
    if (!drafts.has(c.id)) {
      const draft = {body:''};
      drafts.set(c.id,draft);
      item.append(replyForm(c.id,draft));
    }
    item.querySelector('textarea').focus();
  }),btn(closed ? tr('reopen') : tr('resolve'),closed ? 'refresh' : 'check',() =>
    mutate('status',{comment_id:c.id,status:closed?'open':'resolved'})));
  item.append(actions);
  const message = el('div',null,'answerMessage');
  message.setAttribute('role','status');
  item.append(message);
  paintAnswer(c,item);
  if (drafts.has(c.id)) item.append(replyForm(c.id,drafts.get(c.id)));
  return item;
}
function markQuotes(){
  if(!doc) return;
  const items=doc.comments.filter(c=>c.anchor?.exact && !(c.tag==='delete' && c.status==='resolved'))
    .map(({id,anchor,tag})=>({id,anchor,strike:tag==='delete'}));
  if (doc.pdf) return pdfReader?.mark(items);
  items.splice(0,Math.max(0,items.length-200));
  items.reverse();
  frame.contentWindow.postMessage({type:'marks',items},'*');
}
function render(top = false, relabel = false) {
  if (!relabel) markQuotes();
  const y = list.scrollTop;
  const old = new Map();
  if (relabel) {
    for (const item of list.querySelectorAll('article')) old.set(item.dataset.id,item);
  } else urls.splice(0).forEach(url => URL.revokeObjectURL(url));
  const comments = doc.comments.filter(c => filter === 'all' || filter === c.status);
  $('#count').textContent = doc.comments.length;
  pressed('filter', filter);
  list.replaceChildren(...comments.reverse().map(c => {
    const node = thread(c);
    const previous = old.get(c.id);
    if (previous?.classList.contains('selected')) node.classList.add('selected');
    for (const player of previous?.querySelectorAll('audio') ?? []) {
      const target = [...node.querySelectorAll('.listen')].find(b => b.dataset.clip === player.dataset.clip);
      if (!target) continue;
      const playing = !player.paused;
      target.replaceWith(player);
      if (playing) queueMicrotask(() => player.play().catch(() => {}));
    }
    return node;
  }));
  if (!comments.length) {
    const hint = el('div',null,'hint');
    hint.append(icon('emptyArt'),el('strong',filter === 'all' ? tr('first') : tr('emptyFilter')),
      el('span',filter === 'all' ? tr('commentHint') : tr('otherComments')));
    list.append(hint);
  }
  list.scrollTop = top ? 0 : y;
}
function uuid() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return [...crypto.getRandomValues(new Uint8Array(16))].map(v => v.toString(16).padStart(2,'0')).join('');
}
async function mutate(endpoint, payload, onSuccess) {
  if (busy) return;
  lock(true);
  try {
    const result = await api(path(doc.id) + '/' + endpoint,{version:doc.version,...payload});
    onSuccess?.();
    const c = doc.comments.find(x => x.id === payload.comment_id);
    if (endpoint === 'comments') {
      if (!doc.comments.some(x => x.id === result.id)) doc.comments.push(result);
      if (result.audio) refreshVoice(doc);
      filter = 'all';
    } else if (endpoint === 'edit') {
      for (const id of payload.remove) delete voiceResults[id];
      Object.assign(c,result);
      refreshVoice(doc);
      answerConsent = null;
    } else if (endpoint === 'replies') {
      if (!c.replies.some(x => x.id === result.id)) c.replies.push(result);
    } else if (endpoint === 'delete') doc.comments = doc.comments.filter(x=>x.id!==result.id);
    else if (endpoint === 'tag') c.tag = result.tag;
    else c.status = payload.status;
    render(endpoint === 'comments');
    toast({edit:tr('savedEdit'),delete:tr('deleted'),comments:tr('posted'),replies:tr('replied'),tag:tr('tagUpdated'),status:tr('statusUpdated')}[endpoint]);
  } catch (err) {
    if (err instanceof LoginRequired) return;
    if (payload.tag === 'delete' && endpoint === 'comments') return toast(err.message);
    const message = err instanceof GatewayError && ['comments','edit','replies'].includes(endpoint) ?
      tr('draftSaved',{reason:err.message}) : err.message;
    if (endpoint === 'comments' || endpoint === 'edit') $('#composerError').textContent = message;
    else toast(message);
  } finally { lock(false); }
}

const maxClips = 8, MiB = 1024 * 1024, limit = 8 * MiB;
const types = {mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',mp4:'audio/mp4',ogg:'audio/ogg',webm:'audio/webm'};
const sound = $('#sound'), editDialog = $('#editDialog');
document.addEventListener('play',e => {
  if (e.target.matches('audio')) {
    for (const player of document.querySelectorAll('audio')) if (player !== e.target) player.pause();
  }
},true);
const totalBytes = values => values.reduce((size,c) => size+c.size,0);
function controls() {
  const recording = requesting || !!recorder;
  record.classList.toggle('active', !!recorder);
  record.disabled = requesting;
  $('#attach').disabled = $('#cancelEdit').disabled = $('#submit').disabled = recording;
  sound.inert = recording;
  if (!recorder) $('#record span').textContent = requesting ? tr('permission') : clips.length ? tr('addRecording') : tr('record');
  $('#submit span').textContent = tr(editing ? 'save' : 'submit');
  $('#clipInfo').hidden = !clips.length;
  $('#clipInfo').textContent = tr('clipInfo',{n:clips.length,size:(totalBytes(clips)/MiB).toFixed(2)});
}
function showClips(values) {
  for (const player of sound.querySelectorAll('audio')) {
    player.pause();
    URL.revokeObjectURL(player.src);
  }
  clips = values;
  sound.replaceChildren(...clips.map((clip,i) => {
    const row = el('div',null,'clipRow');
    row.append(el('small',String(i+1)));
    if (clip.id) row.append(listenButton(clip));
    else {
      const player = el('audio');
      player.controls = true;
      player.preload = 'metadata';
      player.setAttribute('aria-label',tr('preview')+' '+(i+1));
      player.src = URL.createObjectURL(clip);
      row.append(player);
    }
    const remove = btn('','x',() => {
      showClips(clips.filter(c => c !== clip));
      $('#composerError').textContent = '';
    },'discard');
    remove.title = tr('deleteAudio');
    remove.setAttribute('aria-label',remove.title+' '+(i+1));
    row.append(remove);
    return row;
  }));
  sound.hidden = !clips.length;
  controls();
}
function editComment(comment) {
  if (recorder || requesting) return toast(tr('stopFirst'));
  if (editing || busy) return;
  list.querySelectorAll('audio').forEach(a => a.pause());
  // Borrow the composer without changing the selection, category or unsent draft.
  editing = {comment,body:body.value,clips,receipt,error:$('#composerError').textContent};
  receipt = null;
  body.value = comment.body;
  $('#composerError').textContent = '';
  $('#editQuote').textContent = comment.anchor?.exact || '';
  $('#editQuote').hidden = !comment.anchor?.exact;
  editDialog.append(composer);
  showClips(recordings(comment));
  editDialog.showModal();
  body.focus();
}
function finishEdit() {
  const draft = editing;
  editing = null;
  editDialog.close();
  panel.append(composer);
  body.value = draft.body;
  receipt = draft.receipt;
  $('#composerError').textContent = draft.error;
  showClips(draft.clips);
}
$('#cancelEdit').onclick = finishEdit;
editDialog.oncancel = e => {
  e.preventDefault();
  if (!busy && !recorder && !requesting) finishEdit();
};
function resetComposer() {
  showClips([]);
  pickQuote({});
  body.value = '';
  receipt = null;
  $('#composerError').textContent = '';
}
function attach(values) {
  if (clips.length + values.length > maxClips || totalBytes(clips)+totalBytes(values) > limit)
    throw new Error(tr('clipLimit'));
  const additions = values.map(blob => {
    const mime = types[blob.name?.split('.').pop().toLowerCase()] || blob.type;
    if (!blob.size) throw new Error(tr('audioSize'));
    if (!Object.values(types).includes(mime)) throw new Error(tr('formats'));
    return blob.slice(0,blob.size,mime);
  });
  showClips([...clips,...additions]);
  sound.scrollTop = sound.scrollHeight;
  $('#composerError').textContent = '';
}
$('#attach').onclick = () => $('#file').click();
$('#file').onchange = e => {
  const files = [...e.target.files];
  e.target.value = '';
  if (!files.length) return;
  try { attach(files); }
  catch (err) { $('#composerError').textContent = err.message; }
};
// Meter reads live PCM levels only. MediaRecorder retains the original encoded stream.
function meter(stream) {
  const canvas = $('#meter');
  if(!window.AudioContext || !canvas) return () => {};
  let ctx, anim;
  const close = () => {
    canvas.hidden = true;
    cancelAnimationFrame(anim);
    if(ctx) ctx.close().catch(()=>{});
  };
  try {
    ctx = new AudioContext();
    const analyser = ctx.createAnalyser();
    ctx.createMediaStreamSource(stream).connect(analyser);
    analyser.fftSize = 512;
    const data = new Uint8Array(analyser.fftSize), g = canvas.getContext('2d');
    const heights = new Array(65).fill(0);
    let last=0;
    function draw(now) {
      anim=requestAnimationFrame(draw);
      if(now-last < 45) return;
      last=now;
      analyser.getByteTimeDomainData(data);
      let peak=0;
      for(const n of data) peak=Math.max(peak,Math.abs(n-128));
      heights.shift(); heights.push(Math.max(2,Math.min(44,peak*1.3)));
      g.clearRect(0,0,canvas.width,canvas.height);
      g.fillStyle='#cd4158';
      heights.forEach((h,i)=>g.fillRect(i*10,(48-h)/2,5,h));
    }
    canvas.hidden=false;
    anim=requestAnimationFrame(draw);
  } catch { close(); }
  return close;
}
function stopRecording() {
  if (recorder?.state === 'recording') recorder.stop();
}
window.addEventListener('pagehide',stopRecording);
record.onclick = async () => {
  if (recorder) { stopRecording(); return; }
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    $('#composerError').textContent = tr('noRecorder');
    return;
  }
  const available = limit-totalBytes(clips);
  if (clips.length >= maxClips || available <= 0) {
    $('#composerError').textContent = tr('clipLimit');
    return;
  }
  sound.querySelectorAll('audio').forEach(player => player.pause());
  list.querySelectorAll('audio').forEach(player => player.pause());
  requesting = true;
  controls();
  $('#composerError').textContent = '';
  let stream, stopMeter;
  const release = () => {
    clearInterval(timer);
    stopMeter?.();
    stream?.getTracks().forEach(track => track.stop());
    recorder = null;
    requesting = false;
    controls();
  };
  try {
    stream = await navigator.mediaDevices.getUserMedia({audio:true});
    const mimeType = ['audio/webm;codecs=opus','audio/mp4','audio/ogg;codecs=opus','audio/webm']
      .find(type => MediaRecorder.isTypeSupported(type));
    const rec = new MediaRecorder(stream, mimeType ? {mimeType} : {});
    const chunks = [];
    let size = 0;
    rec.ondataavailable = e => {
      chunks.push(e.data);
      size += e.data.size;
      if (size >= available - 256 * 1024) stopRecording();
    };
    rec.onerror = () => {
      rec.onstop = null;
      release();
      $('#composerError').textContent = tr('interrupted');
    };
    rec.onstop = () => {
      release();
      const mime = (rec.mimeType || chunks[0]?.type || '').split(';')[0].trim().toLowerCase();
      try { attach([new Blob(chunks,{type:mime})]); }
      catch (err) { $('#composerError').textContent = err.message; }
    };
    rec.start(1000);
    recorder = rec;
    stopMeter = meter(stream);
    requesting = false;
    controls();
    const start = Date.now();
    const tick = () => {
      const secs = Math.floor((Date.now()-start)/1000);
      $('#record span').textContent = tr('stop') + ' ' + Math.floor(secs/60) + ':' + String(secs%60).padStart(2,'0');
    };
    tick();
    timer = setInterval(tick,500);
  } catch {
    release();
    $('#composerError').textContent = tr('microphone');
  }
};
function encode(blob) {
  return new Promise((resolve,reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({mime:blob.type,data:reader.result.split(',')[1]});
    reader.onerror = () => reject(new Error(tr('audioReadError')));
    reader.readAsDataURL(blob);
  });
}
composer.onsubmit = async e => {
  e.preventDefault();
  if (busy || recorder || requesting) return;
  const comment = editing?.comment;
  if (!body.value.trim() && !clips.length && comment?.tag !== 'delete') {
    $('#composerError').textContent = tr('emptyComment');
    body.focus();
    return;
  }
  $('#composerError').textContent = '';
  const data = comment ? {
    comment_id:comment.id,expected_edit:comment.edit_id ?? 0,
    remove:recordings(comment).filter(c => !clips.includes(c)).map(c => c.id)
  } : {anchor,tag};
  data.body = body.value.trim();
  const fingerprint = JSON.stringify(data);
  if (receipt?.fingerprint !== fingerprint || receipt.clips !== clips)
    receipt = {fingerprint,clips,id:uuid()};
  lock(true);
  try {
    data.recordings = await Promise.all(clips.filter(c => !c.id).map(encode));
    data.request_id = receipt.id;
  } catch (err) {
    $('#composerError').textContent = err.message;
    return;
  } finally { lock(false); }
  if (comment) await mutate('edit',data,finishEdit);
  else await mutate('comments',data,resetComposer);
};
for (const root of [panel,editDialog]) root.addEventListener('keydown',e => {
  if (e.target.matches('textarea') && e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) {
    e.preventDefault();
    e.target.form.requestSubmit();
  }
  if (!editing && e.key === 'Escape') drawer(false);
});
document.addEventListener('reviewhub-language', () => {
  dismissSelection();
  labelTools();
  updated = formatUpdated();
  if (!$('.private').hidden) connection($('.private').classList.contains('remote'));
  if (!managed && workspaces.has('default')) workspaces.get('default').name = tr('defaultSpace');
  const reload = $('#reload'), font = $('#fontBtn');
  reload.title = doc ? tr('refreshReader') : tr('refreshLibrary');
  reload.setAttribute('aria-label',reload.title);
  font.title = font.getAttribute('aria-pressed') === 'true' ? tr('normal') : tr('larger');
  font.setAttribute('aria-label',font.title);
  for (const node of document.querySelectorAll('.error,#networkMessage,#toast')) {
    node.textContent = translatedError(node.textContent);
  }
  if (doc) {
    frame.title = tr('documentContent');
    const first = toc.querySelector('button');
    if (doc.pdf && !toc.hidden) pdfBookmarks(pdfReader);
    else if (!doc.pdf && first) first.lastChild.nodeValue = tr('backToTop');
    $('#scope').textContent = anchor.exact ? tr('selection') : tr('whole');
    $('#compose span').textContent = anchor.exact ? tr('commentSelection') : tr('write');
    showClips(clips);
    pickers();
    render(false,true);
  } else if (!$('#library').hidden) {
    drawLibrary(catalog ? '' : translatedError($('#emptyText').textContent));
  } else document.title = tr('appTitle');
});
load(routeId(), undefined, activation);
activation = null;

let pdfReader;
function uploadPdf(space, previous) {
  const input = $('#pdfFile');
  input.value = '';
  input.onchange = async () => {
    const file = input.files[0];
    if (!file || busy) return;
    if (!file.size || file.size > 200 * 1024**2) return toast(tr('pdfLimit'));
    if (previous && !confirm(tr('pdfConfirm',{title:previous.title}))) return;
    const button = previous ? $('#pdfUpdate') : $('#uploadPdf');
    if (!button) return;

    button.disabled = true;
    try {
      button.textContent = tr('pdfCheck');
      const {check} = await loadPDFModule();
      await check(file);
      const {token,chunk} = await api('pdf/start',{size:file.size});
      for (let i=0; i*chunk<file.size; i++) {
        button.textContent = Math.floor(i*chunk/file.size*100) + '%';
        await api('pdf/'+token+'/'+i,file.slice(i*chunk,(i+1)*chunk,'application/octet-stream'));
      }
      const result = await api('pdf/finish',{token,workspace:space,
        title:previous?.title || file.name.replace(/\.pdf$/i,'').trim().slice(0,160) || 'PDF',
        doc_id:previous?.id || 'pdf-'+token,base_version:previous?.version || 0});
      if (button.isConnected && (previous ? doc?.id === previous.id : !doc && workspace === space))
        await load(result.id,result.version,null,space);
      else toast(tr('pdfDone',{space}));
    } catch (error) { toast(error.message); }
    finally { button.disabled = false; button.textContent = tr(previous?'pdfRevise':'pdfUpload'); input.value = ''; }
  };
  input.click();
}
$('#uploadPdf').onclick = () => uploadPdf(workspace);
