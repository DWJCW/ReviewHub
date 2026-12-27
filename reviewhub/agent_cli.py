"""Local ReviewHub client and project binding. Run via the signed-in tailnet."""
import argparse
import base64
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys

from . import resources
from .client import Client, ORIGIN, TOOLS, OneThread, folder, write
from .mcp import _validate
from .store import PDF_LIMIT, Conflict, _doc, _workspace


def _project_path(home, root):
    key = sha256(os.fsencode(root.resolve())).hexdigest()
    return folder(folder(home)/"projects")/(key+".json")


def _find(home):
    root = Path.cwd().resolve()
    for base in [root,*root.parents]:
        path=_project_path(home,base)
        if path.exists():
            return base,path
        if (base/'.git').exists() or base == Path.home() or base.parent == base:
            break
    return root,_project_path(home,root)


@contextmanager
def _binding(path):
    with path.with_suffix('.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("invalid binding link")
        state = json.loads(path.read_text('utf-8')) if path.exists() else {}
        yield state


def _save(path, info):
    write(path,json.dumps(info,ensure_ascii=False,indent=2)+"\n")


def _prepare(path, root, workspace, state, doc_id=None, title=None, base=None):
    pdf = path.suffix.lower()==".pdf"
    if path.is_symlink() or not path.is_file() or path.stat().st_size>(PDF_LIMIT if pdf else 10*1024**2):
        raise ValueError("请指定普通 HTML (≤10 MiB) 或 PDF (≤200 MiB) 文件")
    try:
        rel=path.resolve().relative_to(root).as_posix()
    except ValueError:
        raise ValueError("仅能发布当前项目下的 HTML 或 PDF") from None
    if path.suffix.lower() not in ('.html','.htm','.pdf'):
        raise ValueError("仅支持 .html、.htm 和 .pdf 文件")
    old=state.get('documents',{}).get(workspace+'/'+rel,{})
    stem=path.parent.name if path.name=='index.html' else path.stem
    slug=re.sub('[^a-z0-9_-]+','-',stem.lower()).strip('-_')[:35] or 'doc'
    auto=workspace[:22]+'-'+slug+'-'+sha256((workspace+'/'+rel).encode()).hexdigest()[:12]
    doc_id=doc_id or old.get('id') or auto
    _doc(doc_id)
    if old and doc_id != old['id'] and base is None:
        raise ValueError("该文件已关联另一篇文章，请明确文档 ID 和基准版本")
    if pdf:
        return rel, dict(workspace=workspace, doc_id=doc_id, title=title or old.get("title") or stem,
                         pdf=path, base_version=base if base is not None else old.get("version",0))
    source=path.read_bytes().decode('utf-8-sig')
    match=re.search(r'<title[^>]*>([^<]{1,256})</title>',source,re.I)
    inferred=match.group(1).strip()[:160] if match else stem
    job = dict(workspace=workspace, doc_id=doc_id, title=title or old.get('title') or inferred,
               html=source, base_version=base if base is not None else old.get('version', 0))
    try:
        _validate(TOOLS["publish_document"]["inputSchema"], job)
    except ValueError as exc:
        reason = "HTML 文件为空" if not source.strip() else str(exc)
        raise ValueError(f"{rel} · {reason}") from None
    files = {name:key for name,key,_ in resources.collect(path.parent, source)}
    if files:
        job['files'] = files
    return rel, job


def project(client,args):
    if args.cmd=='bind':
        root=Path.cwd().resolve()
        if root in (Path.home(),Path('/')):
            raise ValueError("请在具体项目目录绑定")
        path=_project_path(client.root,root)
    else:
        root,path=_find(client.root)
    with _binding(path) as state:
        if args.cmd=='where':
            return {'project':str(root),'workspace':state.get('workspace'),'documents':state.get('documents',{})}
        ws=args.workspace or state.get('workspace')
        if not ws:
            raise ValueError("请先 bind 工作区 ID，或用 --workspace 指明")
        _workspace(ws)
        if args.cmd=='bind':
            if args.create:
                client.call('create_workspace', workspace=ws, name=args.create)
            elif not any(w['id']==ws for w in client.call('list_workspaces')['workspaces']):
                raise KeyError("工作区不存在，可用 --create 显示名称")
            state['workspace']=ws
            _save(path,state)
            return {'project':str(root),'workspace':ws,'url':ORIGIN+'/?workspace='+ws}
        if args.cmd=='sync':
            reviews=root/'reviews'
            if reviews.is_symlink():
                raise ValueError("不跟随 reviews 符号链接")
            files=[p for p in sorted(reviews.glob('*/index.html'))
                   if not p.parent.is_symlink() and not p.parent.name.startswith('.') and not p.is_symlink()]
            jobs=[_prepare(p,root,ws,state) for p in files]
        else:
            jobs=[_prepare(Path(args.file).absolute(),root,ws,state,args.id,args.title,args.base)]
        execute=args.cmd=='publish' or args.apply
        results=[]
        for rel,job in jobs:
            if not execute:
                results.append({'file':rel, **{k:v for k,v in job.items() if k!='html'}})
                continue
            try:
                if 'pdf' in job:
                    receipt = client.publish_pdf(**job)
                elif job.get('files'):
                    for name,key,data in resources.collect((root/rel).parent, job['html']):
                        if job['files'][name] != key:
                            raise ValueError(f'文件已变化：{name}')
                        endpoint = '/api/agent/stage_resource'
                        if not client.request(endpoint, {'digest':key})['present']:
                            client.request(endpoint, {'digest':key, 'content':base64.b64encode(data).decode()})
                    receipt = client.request('/api/agent/publish_bundle', job)
                else:
                    receipt=client.call('publish_document',**job)
            except Conflict:
                raise Conflict(f"{rel} 与远端冲突。核实空间、ID、版本和原文再发布；未覆盖。") from None
            state.setdefault('documents',{})[ws+'/'+rel]={k:receipt[k] for k in ('id','version','title','sha256')}
            _save(path,state)
            results.append(dict(file=rel,**receipt))
        return {'workspace':ws,'mode':'publish' if execute else 'preview','documents':results}


def update(client):
    import subprocess
    import tempfile
    mime, manifest = client.request('/install/reviewhub.sha256')
    if mime != 'text/plain' or not re.fullmatch(b'[a-f0-9]{64}', manifest):
        raise ValueError('Invalid update manifest')
    mime, package = client.request('/install/reviewhub.pyz')
    if mime != 'application/octet-stream' or sha256(package).hexdigest().encode() != manifest:
        raise ValueError('Update SHA-256 mismatch')
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)/'reviewhub.pyz'
        path.write_bytes(package)
        from .client import HOME
        for command, app in [('install', path), ('doctor', HOME/'reviewhub.pyz')]:
            result = subprocess.run([sys.executable, '-I', str(app), command])
            if result.returncode:
                raise ValueError(f'Update failed: {command}')


def run(args,client):
    cmd=args.cmd
    if cmd=='update':
        return update(client)
    if cmd=='install':
        from .setup_agent import install
        client.call('list_workspaces')
        return install(target=args.target,read_only=args.read_only)
    if cmd=='mcp':
        from .agent_mcp import serve
        return serve(client,read_only=args.read_only)
    if cmd=='doctor':
        import shutil
        rows=client.call("list_workspaces")["workspaces"]
        return dict(url=ORIGIN+'/', connected=True,workspaces=len(rows),
                    available={bin:bool(shutil.which(bin)) for bin in ('codex','agy','ffmpeg')})
    if cmd=='call':
        data=json.loads(args.args if args.args!='-' else sys.stdin.read())
        if not isinstance(data,dict):
            raise ValueError("Expected JSON object")
        if data.get("native"):
            raise ValueError("命令行不打印内嵌录音。用 fetch_audio 获取本地路径。")
        return client.call(args.tool,**data)
    if cmd in ('bind','where','sync','publish'):
        return project(client,args)
    if cmd=='archive':
        rows=[]
        offset=0
        while offset is not None:
            page=client.call('list_documents',workspace=args.workspace,offset=offset,limit=100)
            rows.extend(page['documents'])
            offset=page['next_offset']
        result=[]
        for d in {d['id']:d for d in rows}.values():
            target={'workspace':args.workspace,'doc_id':d['id']}
            versions=client.call('get_document',**target)['versions'] if args.history else [d['version']]
            for v in versions:
                snap=client.pull(version=v,audio=args.audio,include_files=True,**target)
                result.append({k:snap[k] for k in ('doc_id','version','recordings','failed','comments_json')})
        return {'workspace':args.workspace,'complete':not any(d['failed'] for d in result),'snapshots':result}
    if cmd=='ask':
        if not args.send:
            raise ValueError("向指定模型发送选中批注及录音需 --send")
        from .dispatch import dispatch
        store=OneThread(client,args.workspace,args.doc_id,args.version,args.comment_id)
        return dispatch(store,args.doc_id,args.version,args.comment_id,args.provider,
                        convert=args.convert,post=args.post,timeout=args.timeout)
    raise ValueError('Unknown command')


def main():
    os.umask(0o077)
    p=argparse.ArgumentParser(prog='reviewhub.pyz',description='ReviewHub 个人私网客户端')
    s=p.add_subparsers(dest='cmd',required=True)
    setup=s.add_parser('install',help='安装技能并注册本机 MCP')
    setup.add_argument('--target',choices=['auto','both','codex','agy','skill'],default='auto')
    setup.add_argument('--read-only',action='store_true')
    s.add_parser('mcp',help='启动本地 stdio MCP').add_argument('--read-only',action='store_true')
    s.add_parser('update',help='从绑定的私网主机校验并更新客户端和 Skill')
    s.add_parser('doctor',help='检测 Tailscale 文档库与客户端')
    s.add_parser('where',help='查看此项目的工作区和已发布文件映射')
    call=s.add_parser('call',help='调用同名 MCP 工具，JSON 可用 - 从 stdin 读取')
    call.add_argument('tool')
    call.add_argument('args',nargs='?',default='{}')
    bind=s.add_parser('bind',help='将当前项目关联到指定工作区')
    bind.add_argument('workspace')
    bind.add_argument('--create',metavar='NAME')
    pub=s.add_parser('publish',help='发布项目内一份指定的 HTML 或 PDF')
    pub.add_argument('file')
    pub.add_argument('--workspace')
    pub.add_argument('--id')
    pub.add_argument('--title')
    pub.add_argument('--base',type=int)
    sync=s.add_parser('sync',help='预览 reviews/*/index.html；显式 --apply 才会发布')
    sync.add_argument('--workspace')
    sync.add_argument('--apply',action='store_true')
    archive=s.add_parser('archive',help='下载一个工作区，默认所有文档最新版、图片、附件及全部原声')
    archive.add_argument('workspace')
    archive.add_argument('--history',action='store_true')
    archive.add_argument('--audio',choices=['none','open','all'],default='all')
    ask=s.add_parser('ask',help='把指定一条批注发给原生语音客户端')
    ask.add_argument('workspace')
    ask.add_argument('doc_id')
    ask.add_argument('version',type=int)
    ask.add_argument('comment_id')
    ask.add_argument('provider',choices=['codex','agy'])
    ask.add_argument('--send',action='store_true')
    ask.add_argument('--convert',action='store_true')
    ask.add_argument('--post',action='store_true')
    ask.add_argument('--timeout',type=int,default=180)
    try:
        result=run(p.parse_args(),Client())
        if result is not None:
            print(json.dumps(result,ensure_ascii=False,indent=2))
        if isinstance(result,dict) and result.get("complete") is False:
            sys.exit(2)
    except (Conflict,ValueError,OSError,KeyError) as exc:
        sys.exit(f"ReviewHub: {exc}")


if __name__=='__main__':
    main()
