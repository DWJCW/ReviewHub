# ReviewHub

**和 AI 助手一起审阅 PDF 和 HTML 文档。** 划选一句原文，写下问题或留一段语音，回复会出现在原文旁。即使下一稿删掉了这句话，切回旧版仍能看到当时的讨论。

[English](README.md) · [私网部署](deploy/README.md) · [MIT 许可证](LICENSE)

![ReviewHub 审阅界面，左侧高亮原文，右侧显示语音批注和 Agent 回复](docs/ReviewHub.png)

界面提供简体中文、英文和德文。首次按照浏览器语言选择，手动切换会记住偏好。文档和讨论保留原始语言。

## 本机试用

在 macOS 或 Linux 上准备 Python 3.12 或更新版本。本机阅读器只依赖 Python 标准库，无需模型账号。

```sh
git clone https://github.com/DWJCW/ReviewHub.git
cd ReviewHub
python3 -m reviewhub start
```

首次启动会向空库加入示例并打开浏览器。选一篇文章，划选原文，输入批注或点「录音」，然后点「提交」。以后点击高亮就能回到这条讨论。

也可改用 `python3 -m reviewhub serve --seed --port 0`，手动打开终端显示的完整链接。本机激活链接仅能使用一次，10 分钟内有效。按 Ctrl+C 停止服务。

## 发布与修订

另开终端，在仓库根目录运行。把文件名换成自己的 HTML 路径。

```sh
python3 -m reviewhub publish field-notes draft.html --title "田野笔记"
python3 -m reviewhub list
python3 -m reviewhub publish field-notes revised.html --title "田野笔记" --base 1
```

刷新后可在阅读页切换版本。`--base 1` 表示基于第一版修订，若已有更新版本，发布会提示冲突。每版单独保留批注。

支持单个 UTF-8 HTML 文件，最大 10 MiB。阅读器保存原文件，展示时保留标题、列表、表格、折叠区、行内和独立显示的 MathML 公式，以及内嵌 PNG、JPEG、WebP 图片，过滤脚本、自定义样式和外部资源。

发布图片时优先把 PNG、JPEG、WebP 放到 HTML 同级的 `assets/`。ZIP 等下载文件放在 `attachments/`。只收集显式引用的文件，文件名可用中英文、数字、空格、短横线、下划线、括号和点。禁止符号链接和上级路径。HTML 以外的文件单个最大 16 MiB，合计最大 100 MiB，最多 200 个。

```html
<img src="assets/chart.png" alt="实验结果">
<a href="attachments/example.zip" download>示例文件</a>
```

用 `rh sync` 预览清单，或直接执行 `rh publish reviews/report/index.html`。文件按 SHA-256 去重，修改附件会创建新版本。仅下载可信附件。私网安装页提供独立的官方 Skill ZIP。对 Agent 说“更新 ReviewHub”或运行 `rh update` 同步客户端和技能，旧客户端请重跑安装页命令。

在 HTML 或 PDF 中选中文字，浮动菜单会显示「提问」「讨论」「修改建议」「删除」。前三项打开批注输入框。「删除」直接在选文上加删除线，原文件保持不变。解决这条批注可隐藏正文里的删除线，重新打开可恢复。要永久删除批注，请点击批注卡片上的垃圾桶并确认，关联的回复和录音也会删除。

进入具体工作区，点击「上传 PDF」即可发布单个不超过 **200 MiB** 的 PDF。浏览器按需读取 128 KiB 字节范围，既有 1 MiB 上传与存储分块不变。弱网读取时显示加载状态，并对暂时失败自动重试。阅读器通用静态资源压缩后按版本缓存；PDF 字节与批注不进入浏览器持久缓存。上下连续滚动时只渲染视口附近的页面。可缩放、输入页码跳转，或打开「章节目录」查看内嵌书签。请在同一页内选中文字批注。点击批注引用可定位回原页。「上传新版」保留旧版和对应讨论。请选择未加密的 PDF。纯扫描页可阅读，但选文需要文字层。
## 接入 Agent

**本机审阅单篇文档时**，把 MCP 客户端的工作目录设为仓库根目录，启动命令设为 `python3 -m reviewhub mcp field-notes`。默认可读各版本、查看批注及录音元信息、追加回复。加 `--allow-publish` 后可发布新版。

**跨设备审阅时**，按[部署指南](deploy/README.md)配置 Tailscale 私网服务，再访问自己站点的 `/install` 安装 Skill 和工作区 MCP 客户端。可以跨版本查找未解决问题、获取原始录音、回复及发布。只需读取时用 `install --read-only`。手机浏览无需安装 Agent 客户端，点页面底部的「批注」即可查看讨论。

工作区用于分类。移动文档时，所有版本和讨论一起移动。同一所有者授权的设备可访问整个库。请保留本机服务的回环地址，跨设备使用私网入口。

## 让模型起草一条回复

在本机库里打开待处理批注，复制 ID 并替换下方的 `COMMENT_ID`。**这条命令会通过已登录的客户端向模型发送标题、版本、标签、选文、批注和所附录音。** 请先确认有权分享这些内容。

```sh
python3 -m reviewhub ask field-notes 1 COMMENT_ID codex --send
```

可将 `codex` 换成 `agy`。默认只在终端显示草稿，添加 `--post` 会直接回帖。每段录音最多 8 MiB，保留原声，不自动转写。WAV 和 MP3 可直接发送。可信的 WebM、Ogg 或 MP4 录音可加 `--convert`，由本机 FFmpeg 生成 WAV 副本。

浏览器导出的 JSON 只包含当前版本批注及音频元信息。完整备份请用 `python3 -m reviewhub backup "$HOME/reviewhub-backup.sqlite3"`，目标文件须尚未创建，并妥善保管其中的原文和录音。

### 在原文旁提问

在[已开启此功能的私网主机](deploy/README.md#optional-question-answers)上，点击开放提问旁的「AI 回答」。主机上的 Codex 将所选问题、原文节选、最近讨论与随附录音发给模型。生成的答案只追加到这条讨论，文档保持原样。此功能默认关闭。
