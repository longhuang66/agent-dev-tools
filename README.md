# Agent Dev Tools

四个零依赖的 Python 小工具，解决用 AI 写代码时的实际问题：看懂陌生仓库、省 token、查网页的 AI 味。全部只用标准库，下载单个文件就能跑。

## 工具一览

### repo_dig.py — 扒仓库简报
只读扫描一个本地代码目录（不执行目标代码），输出 Markdown 简报：许可证、结构地图、入口文件、核心函数/类索引。接手陌生开源项目时先跑它。

```bash
python3 repo_dig.py <目录> --out 简报.md
```

### code_graph.py — 代码结构图
用 AST 解析 Python 目录，输出模块/类/函数/调用关系的 JSON + 离线 HTML 图。改代码前先看影响范围；给 AI 喂结构而不是整仓源码，省 token。

```bash
python3 code_graph.py <目录> --out-dir out
```

### log_compress.py — 日志压缩（可逆）
把日志/命令输出压缩后再喂给 AI：去颜色码、折叠进度条与重复行、剥时间戳、截断超长行，错误行豁免。默认另存原文并记录 sha256，或 `--embed` 把原文嵌进输出尾部，随时可恢复。

```bash
python3 log_compress.py app.log -o app.min.txt
python3 log_compress.py --restore app.min.txt
```

### ai_slop_check.py — AI 味检测
扫描 HTML/CSS，按 25 条规则给「AI 味」打分并列出命中清单（渐变滥用、emoji 当图标、千篇一律的卡片布局等）。分数越高 AI 味越重；它是门禁信号，不是审美判决。

```bash
python3 ai_slop_check.py index.html --fail-above 40
```

## 说明

这些工具的方法蒸馏自 2026 年 GitHub 热榜项目的思路（Graphify、RTK、Caveman、设计类技能等），代码均为原创实现，未复制任何外部仓库的文本或代码。

## 许可证

MIT
