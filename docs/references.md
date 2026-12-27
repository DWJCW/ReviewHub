# Design references

ReviewHub is an independent implementation. These projects were studied as design references. No source, scripts or assets from them are bundled.

| 仓库 | 提交与许可 | 对照位置 | 本项目的取舍 |
|---|---|---|---|
| [Plannotator](https://github.com/backnotprop/plannotator) | `ef0770b6cf0605cf696a47ee3badf9b6f8720292` · MIT OR Apache-2.0 | `packages/ui/components/html-viewer/HtmlViewer.tsx` 与同目录下的沙箱测试，`apps/hook/server/inbox-call-command.ts` | 采用隔离阅读副本和受限消息桥。保留文档版本作为长期对象。未来将来源会话绑定交给经过认证的适配器，避免正文或工具参数自报身份。 |
| [Hypothesis Client](https://github.com/hypothesis/client) | `1c9d82c8beed244d42cb2f685ae17fdf4824ad70` · BSD-2-Clause | `src/annotator/anchoring/html.ts`、`match-quote.ts` | 多种选择器都要校对原文。原型使用版本、块标识、选文和上下文，在匹配不唯一时拒绝跳转。后续增加 TextPosition 与跨版本迁移建议。 |
| [Agentation](https://github.com/benjitaylor/agentation) | `f27a3d8975e28f2e7b4e4e1759645a6db7c2397b` · PolyForm Shield 1.0.0，包含竞争用途限制 | `mcp/src/server/mcp.ts` 的 session、pending 和 watch 工具职责 | 仅作功能对照。分开领取、答复和用户验收。 |
