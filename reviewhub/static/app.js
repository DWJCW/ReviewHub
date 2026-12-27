'use strict';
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
const tags = {question:'提问', discuss:'讨论', edit:'修改建议'};
const drafts = new Map(), urls = [];
let doc, catalog, lastRead, busy = false, filter = 'all', tag = 'question', anchor = {};
let clip, recorder, requesting = false, toastTimer, receipt, timer;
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
  $('#outline').hidden = $('#fontBtn').hidden = $('#panelBtn').hidden = selector !== 'main';
  $('#actions').hidden = !['main','#library'].includes(selector);
  $('#versionPick').hidden = $('#home').hidden = $('#articleTitle').hidden = $('#export').hidden = selector !== 'main';
  $('#articleSpace').hidden = selector !== 'main';
  $('#reload').title = selector === 'main' ? '刷新文章和批注' : '刷新文档库';
  $('#reload').setAttribute('aria-label', $('#reload').title);
}
function login(message = '') {
  if ($('#workspaceDialog').open) $('#workspaceDialog').close();
  view('#auth');
  catalog = undefined;
  workspaces.clear();
  $('#workspaceList').replaceChildren();
  $('#libraryTitle').textContent = '文档库';
  $('#spaceId').textContent = '';
  lastRead = null;
  $('#lastTitle').textContent = $('#lastVersion').textContent = '';
  $('#documents').replaceChildren();
  $('#search').value = '';
  $('#libraryCount').textContent = '';
  $('#pendingFilter').setAttribute('aria-pressed','false');
  document.title = 'ReviewHub · 文章审阅';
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
  $('#connection').textContent = remote ? '私网连接' : location.port==='18876' ? '审阅服务器' : '本机空间';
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
class LoginRequired extends Error {}
class GatewayError extends Error {
  constructor(status) {
    const reason = {
      401: '未能验证 Tailscale 身份。请确认本机已连接 Tailscale，并使用本人的账号登录后重试。',
      403: '私网网关拒绝了访问。请确认使用的是获准访问的 Tailscale 账号和 ReviewHub 私网地址后重试。'
    };
    super(reason[status] || (status ? '审阅服务暂时不可用，请稍后重试。' :
      '未能连接审阅服务。请检查网络和本机 Tailscale 连接，恢复后重试。'));
  }
}
async function api(path, data, {audio = false, code, signal} = {}) {
  const headers = {};
  if (direct && (path === 'session' || path === 'logout')) throw new Error('私网连接由 Tailscale 管理。');
  if (path === 'session') headers.Authorization = 'Bearer ' + code;
  const init = {headers, referrerPolicy:'same-origin', cache:'no-store', credentials:direct ? 'omit' : 'same-origin', redirect:'error', signal};
  if (data) {
    headers['Content-Type'] = 'application/json';
    init.method = 'POST';
    init.body = JSON.stringify(data);
  }
  let r;
  try {
    r = await fetch('/api/' + path, init);
    if (r.ok) return audio ? await r.blob() : await r.json();
  } catch (err) {
    if (direct) throw new GatewayError();
    throw err;
  }
  if (!r.ok) {
    if (direct && (r.status === 401 || r.status === 403 || r.status >= 500)) throw new GatewayError(r.status);
    if (r.status === 401) {
      login(path === 'session' ? '激活码无效、已使用或已过期，请重新生成。' : '');
      throw new LoginRequired();
    }
    const error = new Error((await r.json().catch(() => ({}))).error || '请求失败 ' + r.status);
    error.status = r.status;
    throw error;
  }
}
const path = id => 'docs/' + encodeURIComponent(id);
function pressed(attr, value) {
  document.querySelectorAll('[data-' + attr + ']').forEach(node =>
    node.setAttribute('aria-pressed', String(node.dataset[attr] === value)));
}
function drawer(open) {
  panel.classList.toggle('expanded', open);
  $('#toggle').setAttribute('aria-expanded', String(open || !mobile.matches));
}
function responsive() {
  $('#toggle').disabled = !mobile.matches;
  drawer(false);
}
mobile.addEventListener('change', responsive);
responsive();
$('#toggle').onclick = () => drawer(!panel.classList.contains('expanded'));
$('#close').onclick = () => drawer(false);
$('#compose').onclick = () => { drawer(true); body.focus(); };
function pickQuote(value) {
  anchor = value;
  if (!value.exact) frame.contentWindow?.postMessage({type:"clear"}, "*");
  $('.quoteBox').hidden = !value.exact;
  $('#quote').textContent = value.exact || '';
  $('#scope').textContent = value.exact ? '选文' : '全文';
  $('#compose span').textContent = value.exact ? '批注选文' : '写批注';
}
const toc = $('#chapters');
function showOutline(show) {
  toc.hidden = !show;
  $('#tocBtn').setAttribute('aria-expanded', String(show));
}
$('#tocBtn').onclick = () => showOutline(toc.hidden);
document.addEventListener('click', e => { if(!$('#outline').contains(e.target)) showOutline(false); });
document.addEventListener('keydown', e => { if(e.key === 'Escape') showOutline(false); });
$('#fontBtn').onclick = function () {
  const large = this.getAttribute('aria-pressed') !== 'true';
  this.setAttribute('aria-pressed', String(large));
  this.title = large ? '恢复正文字号' : '放大正文字号';
  this.setAttribute('aria-label',this.title);
  frame.contentWindow.postMessage({type:'size',large}, '*');
};
$('#panelBtn').onclick = function () {
  const only = $('main').classList.toggle('focus');
  this.setAttribute('aria-pressed',String(only));
};
function jump(value, item) {
  for (const other of list.children) other.classList.toggle('selected',item === other);
  drawer(false);
  frame.contentWindow.postMessage({type:'focus',anchor:value}, '*');
}
window.addEventListener('message', e => {
  if (!doc || e.source !== frame.contentWindow || e.origin !== 'null') return;
  if (e.data?.type === 'thread' && !busy && doc?.comments.some(c=>c.id===e.data.id)) {
    $('main').classList.remove('focus');
    $('#panelBtn').setAttribute('aria-pressed','false');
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
    markQuotes();
    toc.replaceChildren(articleWorkspace());
    ['回到开头',...e.data.titles.slice(0,100)].forEach((label,n)=>{
      if(typeof label !== 'string') return;
      const action = btn(label.slice(0,96),null,()=>{
        showOutline(false);
        drawer(false);
        frame.contentWindow.postMessage({type:'chapter',index:n-1},'*');
      });
      action.prepend(el('span',n ? String(n).padStart(2,'0') : '↑'));
      toc.append(action);
    });
    return;
  }
  if (e.data?.type === 'unmatched') return toast('无法唯一定位这段选文，请在正文中核对。');
  if (e.data?.type !== 'selection' || busy) return;
  const source = e.data.anchor;
  if (typeof source?.exact !== 'string' || !source.exact.trim()) return;
  const value = {};
  for (const [field, max] of Object.entries({exact:65536,prefix:4096,suffix:4096,blockId:1024})) {
    const s = source[field] ?? '';
    if (typeof s !== 'string' || s.length > max || s.includes('\0')) return;
    value[field] = s;
  }
  pickQuote(value);
  $('main').classList.remove('focus');
  $('#panelBtn').setAttribute('aria-pressed','false');
});
$('#quote').onclick = () => jump(anchor);
$('#clear').onclick = () => pickQuote({});
for (const b of document.querySelectorAll('[data-tag]')) b.onclick = () => pressed('tag', tag = b.dataset.tag);
for (const b of document.querySelectorAll('[data-filter]')) b.onclick = () => {
  filter = b.dataset.filter;
  render(true);
};
function changed() {
  return body.value || clip || recorder || requesting || [...drafts.values()].some(d => d.body);
}
window.onbeforeunload = e => { if (changed()) { e.preventDefault(); e.returnValue = ''; } };
if (!direct) $('#logout').onclick = async () => {
  if (busy) return;
  if (changed() && !confirm('锁定会清除未提交的草稿，继续吗？')) return;
  lock(true);
  try {
    await api('logout', {});
    login();
  } catch (err) {
    if (!(err instanceof LoginRequired)) toast('未能确认会话已注销。请检查连接后再次锁定。');
  } finally { lock(false); }
};
function lock(state) {
  busy = state;
  for (const selector of ['header','main','#library','#auth','#networkIssue']) $(selector).inert = state;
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
  versions.title = '最新版本 v' + Math.max(...doc.versions);
  document.title = doc.title + ' · ReviewHub';
}
function spaceFor(d) {
  const id = d.workspace || 'default';
  return workspaces.get(id) || {id,name:id === 'default' ? '默认工作区' : id};
}
function articleWorkspace() {
  const space = spaceFor(doc);
  const info = el('div',null,'chapterSpace');
  info.append(el('small','所属工作区'),el('strong',space.name),el('code',space.id));
  return info;
}
async function fetchLibrary() {
  const data = await api('docs');
  connection(data.remote);
  catalog = data.documents;
  answersEnabled = data.answers === true;
  managed = Array.isArray(data.workspaces) && data.workspaces.length > 0;
  const spaces = managed ? data.workspaces :
    [{id:'default',name:'默认工作区',doc_count:catalog.length,open_count:catalog.reduce((n,d)=>n+d.open_count,0)}];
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
  item.title = space.name + (space.id ? ' · ' + space.id : '') + ' · ' + space.open_count + ' 条待处理批注';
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
  const all = {id:'',name:'全部文档',doc_count:catalog?.length || 0,
    open_count:catalog?.reduce((n,d)=>n+d.open_count,0) || 0};
  $('#workspaceList').replaceChildren(...[all,...workspaces.values()].map(workspaceButton));
  const active = workspaces.get(workspace);
  $('#newWorkspace').hidden = !managed;
  $('#renameWorkspace').hidden = !managed;
  $('#spaceMeta').hidden = !active;
  $('#spaceId').textContent = active?.id || '';
  $('#libraryTitle').textContent = active?.name || '文档库';
  $('.libraryHead').classList.toggle('longName', $('#libraryTitle').textContent.length > 14);
  document.title = $('#libraryTitle').textContent + ' · ReviewHub';
}
function editWorkspace(action, source) {
  const move = action === 'move', create = action === 'create';
  const space = move ? spaceFor(source) : workspaces.get(workspace);
  $('#workspaceTitle').textContent = move ? '移动文档' : create ? '新建工作区' : '重命名工作区';
  $('#workspaceSave').textContent = move ? '移动' : create ? '创建' : '保存';
  $('#workspaceHint').textContent = move ?
    '《' + source.title + '》的所有版本和批注将一起移出「' + space.name + '」。原文档链接保持不变。' :
    create ? '工作区 ID 用于分享链接和 Agent 发布。创建后可修改名称。' :
    '修改名称后，工作区 ID 和原有链接保持不变。';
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
      $('#workspaceError').textContent = '请输入工作区名称。';
      workspaceName.focus();
      return;
    }
    if (create && slug && !/^[a-z0-9][a-z0-9_-]{0,47}$/.test(slug)) {
      $('#workspaceError').textContent = 'ID 请以小写字母或数字开头，可包含短横线和下划线，最多 48 个字符。';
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
      toast(create ? '工作区已创建' : move ? '已移入「' + workspaces.get(data.workspace).name + '」' : '工作区已重命名');
    } catch (err) {
      if (err instanceof LoginRequired) return;
      if (saved) {
        workspaceDialog.close();
        toast('变更已保存，但未能加载文档列表。请刷新文档库。');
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
const updated = new Intl.DateTimeFormat('zh-CN', {year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
function documentRow(d) {
  const row = btn('',null,() => load(d.id),'docRow');
  row.dataset.id = d.id;
  const title = el('span',null,'docName'), emblem = el('span',null,'docIcon');
  emblem.append(icon('docIcon'));
  const text = el('span');
  text.append(el('strong',d.title), el('small',workspace ? d.id : spaceFor(d).name + '  ·  ' + d.id));
  title.append(emblem,text);
  const badge = el('span',d.open_count ? d.open_count + ' 条待处理' : '暂无待处理',d.open_count ? 'unread' : 'quiet');
  const time = el('time',updated.format(new Date(d.updated_at)));
  time.dateTime = d.updated_at;
  row.append(title,el('span','v' + d.version,'latest'),badge,time,icon('nextIcon'));
  const entry = el('div',null,'docEntry');
  entry.append(row);
  if (managed && workspaces.size > 1) {
    const move = btn('移动','moveIcon',() => editWorkspace('move',d),'moveDoc');
    move.dataset.id = d.id;
    move.title = '移动《' + d.title + '》到其他工作区';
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
    '找到 ' + found.length + ' 篇文档，共 ' + all.length + ' 篇' :
    '共 ' + all.length + ' 篇文档 · 最新版本中有 ' + total + ' 条待处理批注';
  $('#documents').replaceChildren(...found.map(documentRow));
  $('#empty').hidden = !!found.length;
  $('.docLabels').hidden = !found.length;
  $('#emptyTitle').textContent = error ? '无法打开文档库' : all.length ? '没有符合条件的文档' : '还没有文档';
  $('#emptyText').textContent = error || (all.length ? '试试其他关键词，或清除筛选条件。' :
    workspace && catalog?.length ? '在「全部文档」中点击移动，或让 Agent 向当前工作区发布文档。' :
      '通过 ReviewHub 发布第一篇文档后，刷新此页即可开始审阅。');
  $('#retry').textContent = !all.length && workspace && catalog?.length ? '查看全部文档' : all.length ? '清除筛选' : '刷新';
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
// A newly mounted iframe avoids adding a hidden history entry for each revision.
function mountFrame(html) {
  const next = frame.cloneNode(false);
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
    toc.replaceChildren();
    showOutline(false);
    mountFrame('');
    $('main').classList.remove('focus');
    $('#panelBtn').setAttribute('aria-pressed','false');
  }
  view('#library');
  document.title = '文档库 · ReviewHub';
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
  if (switching && (recorder || requesting || (changed() && !confirm('切换会清除未提交的草稿，继续吗？')))) {
    if (recorder || requesting) toast('请先结束录音');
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
        toast(id ? '未找到这篇文档，请从文档库选择。' : '未找到该工作区，已显示全部文档。');
        history.replaceState({workspace},'',routeURL());
      } else if (refreshingLibrary) toast('文档库已刷新');
      showLibrary();
      syncRoute();
      return;
    }
    const next = await api(path(id) + (version ? '?version=' + Number(version) : ''));
    const same = doc && !switching;
    doc = next;
    workspace = selected === null ? spaceFor(doc).id : workspaces.has(selected) ? selected : '';
    if (!same) {
      drafts.clear();
      resetComposer();
      drawer(false);
      filter = 'all';
      mountFrame(doc.frame);
    }
    view('main');
    pickers();
    render(!same);
    syncRoute(doc.id);
    if (same) toast(doc.version < Math.max(...doc.versions) ? '已刷新，可在版本菜单中查看新版' : '已刷新');
  } catch (err) {
    if (err instanceof LoginRequired) return;
    if (err instanceof GatewayError && !doc) {
      $('#networkMessage').textContent = err.message;
      $('#networkRetry').onclick = () => load(id,version,undefined,selected);
      view('#networkIssue');
      return;
    }
    if (code) login(err instanceof TypeError ? '未能激活，请检查连接并重新打开激活链接。' : err.message);
    else if (doc) { syncRoute(doc.id); pickers(); toast(err.message); }
    else if (!$('#auth').hidden) $('#authError').textContent ||= err.message;
    else {
      history.replaceState({workspace},'',routeURL());
      if (catalog) toast('加载失败，请稍后重试。');
      showLibrary(catalog ? '' : err.message);
    }
  } finally { lock(false); }
}
$('#home').onclick = () => load();
window.addEventListener('popstate', () => {
  if (!$('#auth').hidden) return;
  if (busy) { syncRoute(doc?.id); return; }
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
  if (!code) return login('请输入一次性激活码。');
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
    if (!(err instanceof LoginRequired)) toast('导出失败 · ' + err.message);
    return;
  } finally { lock(false); }
  const link = el('a');
  link.href = URL.createObjectURL(new Blob([JSON.stringify({id,title,version,comments},null,2)], {type:'application/json'}));
  link.download = id + '-v' + version + '-comments.json';
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
  if (comments.some(c => c.audio)) toast('JSON 包含语音信息，不含音频文件');
};
function date(s) {
  const t = new Date(s);
  const node = el('time', t.toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'}));
  node.dateTime = s;
  node.title = t.toLocaleString();
  return node;
}
async function playback(id, button) {
  button.disabled = true;
  try {
    const blob = await api('audio/' + encodeURIComponent(id), null, {audio:true});
    if (!button.isConnected) return;
    const player = el('audio');
    player.controls = true;
    player.src = URL.createObjectURL(blob);
    urls.push(player.src);
    button.replaceWith(player);
    player.play().catch(() => toast('请使用播放器播放语音'));
  } catch (err) {
    if (!(err instanceof LoginRequired)) toast(err.message);
    button.disabled = false;
  }
}
function replyForm(id, draft) {
  const form = el('form'), text = el('textarea'), row = el('div',null,'row');
  text.placeholder = '写下回复…';
  text.setAttribute('aria-label','回复内容');
  text.value = draft.body;
  text.maxLength = 16000;
  text.required = true;
  text.oninput = () => { draft.body = text.value; draft.request = null; };
  const send = el('button','发送回复','primary');
  row.append(btn('取消',null,() => { drafts.delete(id); render(); }),send);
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
    toast('批注 ID 已复制');
  } catch {
    window.prompt('请手动复制批注 ID', id);
  }
}
function replyNode(r) {
  const reply = el('div',null,'reply');
  reply.append(el('b',r.author === 'agent' ? 'Agent' : '我'),date(r.created_at),el('p',r.body));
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
  const label = job?.pending ? '回答中' : job?.done ? '查看回答' : job?.error ? '重试' : 'AI 回答';
  const button = btn(label,'spark',() => ask(c),'aiAnswer');
  button.disabled = !!job?.pending;
  button.title = job?.pending ? '正在等待 Codex 回答，可继续阅读' : '通过审阅服务器上的 Codex 客户端向 OpenAI 模型提问';
  slot.append(button);
  if (job?.error) message.textContent = job.error;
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
  $('#answerPreview').textContent = c.replies.at(-1)?.body || c.body || '语音提问';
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
          throw new Error(result.error || '未能生成回答，请重试。');
        }
        if (result.state === 'done') { job.done = true; break; }
        if (result.state !== 'pending' || !/^[a-f0-9]{32}$/i.test(result.job_id)) {
          throw new Error('无法确认回答状态，请重试。');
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
      throw new Error('回答已完成，请刷新讨论。');
    }
    // Replies are append-only. Preserve a local reply acknowledged after this GET began.
    const known = new Set(fresh.replies.map(r => r.id));
    target.replies = [...fresh.replies,...target.replies.filter(r => !known.has(r.id))];
    answerJobs.delete(key);
    updateAnswer(job,true);
    toast('AI 回答已追加到讨论');
  } catch (err) {
    job.pending = false;
    if (job.jobId && !job.done && err.status === 404) {
      job.failed = true;
      job.error = '回答任务已过期。请先刷新讨论，若尚无回答，可重试提问。';
    } else job.error = signal.aborted ? '等待超时，稍后重试可查询回答进度。' :
      job.done ? '回答已完成，暂时无法读取。请点击「查看回答」。' : err.message;
    updateAnswer(job);
  } finally { clearTimeout(timer); }
}
function thread(c) {
  const item = el('article'), meta = el('div',null,'meta'), actions = el('div',null,'row');
  item.dataset.id = c.id;
  const badge = el('span', tags[c.tag], 'badge'), closed = c.status === 'resolved';
  badge.dataset.tag = c.tag;
  badge.prepend(icon({question:'question',discuss:'note',edit:'pen'}[c.tag]));
  meta.append(badge,el('small',closed ? '✓ 已解决' : '待处理'),date(c.created_at));
  item.append(meta);
  if (c.anchor?.exact) item.append(btn(c.anchor.exact,null,() => jump(c.anchor,item),'quote'));
  if (c.body) item.append(el('p',c.body));
  if (c.audio) {
    const play = btn('播放语音 · ' + Math.ceil(c.audio.size/1024) + ' KB','play',() => playback(c.audio.id,play));
    play.className = 'listen';
    item.append(play);
  }
  const replies = el('div',null,'replyList');
  replies.append(...c.replies.map(replyNode));
  item.append(replies);
  const copy = btn('ID','copy',() => copyId(c.id),'copyId');
  copy.title = '复制批注 ID';
  copy.setAttribute('aria-label',copy.title);
  actions.append(copy,el('span',null,'answerSlot'),btn('回复','reply',() => {
    if (!drafts.has(c.id)) {
      const draft = {body:''};
      drafts.set(c.id,draft);
      item.append(replyForm(c.id,draft));
    }
    item.querySelector('textarea').focus();
  }),btn(closed ? '重新打开' : '解决',closed ? 'refresh' : 'check',() =>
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
  const items=doc.comments.filter(c=>c.anchor?.exact).slice(-200).reverse().map(({id,anchor})=>({id,anchor}));
  frame.contentWindow.postMessage({type:'marks',items},'*');
}
function render(top = false) {
  markQuotes();
  const y = list.scrollTop;
  urls.splice(0).forEach(url => URL.revokeObjectURL(url));
  const comments = doc.comments.filter(c => filter === 'all' || filter === c.status);
  $('#count').textContent = doc.comments.length;
  pressed('filter', filter);
  list.replaceChildren(...comments.reverse().map(thread));
  if (!comments.length) {
    const hint = el('div',null,'hint');
    hint.append(icon('emptyArt'),el('strong',filter === 'all' ? '留下第一条批注' : '此分类暂无批注'),
      el('span',filter === 'all' ? '划选正文，针对原文提问或讨论。\n也可以直接录音，评论全文。' : '切换到「全部」查看其他批注。'));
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
      filter = 'all';
    } else if (endpoint === 'replies') {
      if (!c.replies.some(x => x.id === result.id)) c.replies.push(result);
    } else c.status = payload.status;
    render(endpoint === 'comments');
    toast({comments:'批注已提交',replies:'回复已发送',status:'状态已更新'}[endpoint]);
  } catch (err) {
    if (err instanceof LoginRequired) return;
    const message = err instanceof GatewayError && endpoint !== 'status' ?
      '尚未确认提交，草稿已保留在此页。' + err.message : err.message;
    if (endpoint === 'comments') $('#composerError').textContent = message;
    else toast(message);
  } finally { lock(false); }
}

const limit = 8 * 1024 * 1024;
const types = {mp3:'audio/mpeg',wav:'audio/wav',m4a:'audio/mp4',mp4:'audio/mp4',ogg:'audio/ogg',webm:'audio/webm'};
const preview = $('#sound audio');
function controls() {
  record.classList.toggle('active', !!recorder);
  record.disabled = requesting;
  $('#attach').disabled = $('#discard').disabled = $('#submit').disabled = requesting || !!recorder;
  if (!recorder) $('#record span').textContent = requesting ? '等待授权…' : clip ? '重录' : '录音';
}
function audioClip(blob) {
  if (preview.hasAttribute('src')) {
    preview.pause();
    URL.revokeObjectURL(preview.src);
    preview.removeAttribute('src');
  }
  clip = blob;
  if (clip) preview.src = URL.createObjectURL(clip);
  $('#sound').hidden = !clip;
  controls();
}
function resetComposer() {
  audioClip(null);
  pickQuote({});
  body.value = '';
  receipt = null;
  $('#composerError').textContent = '';
}
function attach(blob, mime) {
  if (!blob.size || blob.size > limit) throw new Error('音频为空或超过 8 MiB，请重新录制或选择更小的文件。');
  if (!Object.values(types).includes(mime)) throw new Error('支持 MP3、M4A、MP4、WebM、Ogg 和 WAV 音频。');
  audioClip(blob.slice(0,blob.size,mime));
  $('#composerError').textContent = '';
}
$('#discard').onclick = () => audioClip(null);
$('#attach').onclick = () => $('#file').click();
$('#file').onchange = e => {
  const file = e.target.files[0];
  if (!file) return;
  e.target.value = '';
  try { attach(file,types[file.name.split('.').pop().toLowerCase()] || file.type); }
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
    $('#composerError').textContent = '此浏览器无法录音，请使用回形针上传音频。';
    return;
  }
  preview.pause();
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
      if (size >= limit - 256 * 1024) stopRecording();
    };
    rec.onerror = () => {
      rec.onstop = null;
      release();
      $('#composerError').textContent = '录音中断，请重试。';
    };
    rec.onstop = () => {
      release();
      const mime = (rec.mimeType || chunks[0]?.type || '').split(';')[0].trim().toLowerCase();
      try { attach(new Blob(chunks),mime); }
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
      $('#record span').textContent = '停止 ' + Math.floor(secs/60) + ':' + String(secs%60).padStart(2,'0');
    };
    tick();
    timer = setInterval(tick,500);
  } catch {
    release();
    $('#composerError').textContent = '无法开启麦克风，请检查权限，或用回形针上传音频。';
  }
};
function encode(blob) {
  return new Promise((resolve,reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({mime:blob.type,data:reader.result.split(',')[1]});
    reader.onerror = () => reject(new Error('音频读取失败，请重试。'));
    reader.readAsDataURL(blob);
  });
}
composer.onsubmit = async e => {
  e.preventDefault();
  if (busy || recorder || requesting) return;
  if (!body.value.trim() && !clip) {
    $('#composerError').textContent = '请输入批注或添加语音。';
    body.focus();
    return;
  }
  $('#composerError').textContent = '';
  const data = {anchor,body:body.value.trim(),tag};
  const fingerprint = JSON.stringify(data);
  if (receipt?.fingerprint !== fingerprint || receipt.clip !== clip)
    receipt = {fingerprint,clip,id:uuid()};
  lock(true);
  try {
    data.audio = clip ? await encode(clip) : null;
    data.request_id = receipt.id;
  } catch (err) {
    $('#composerError').textContent = err.message;
    return;
  } finally { lock(false); }
  await mutate('comments',data,resetComposer);
};
panel.addEventListener('keydown',e => {
  if (e.target.matches('textarea') && e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.isComposing) {
    e.preventDefault();
    e.target.form.requestSubmit();
  }
  if (e.key === 'Escape') drawer(false);
});
load(routeId(), undefined, activation);
activation = null;
