#!/usr/bin/env python3
"""repo_dig.py — 扒一个本地代码目录，输出 Markdown 简报（只读，不执行目标代码）。

蒸馏自 2026-12-29 扒 morluto/rea 源码的经验：先许可证、再结构地图、
再入口、再核心索引。纯标准库。

用法: python3 repo_dig.py <目录> [--out 简报.md] [--max-index 200]
"""
import argparse, ast, json, os, re, sys
from collections import Counter, defaultdict
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__", "dist",
             "build", ".next", "target", "runs", "models", ".tox", "vendor"}
LANG = {".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".js": "JavaScript",
        ".mjs": "JavaScript", ".cjs": "JavaScript", ".java": "Java", ".go": "Go",
        ".rs": "Rust", ".c": "C", ".h": "C", ".cpp": "C++", ".cs": "C#", ".sh": "Shell",
        ".md": "Markdown", ".json": "JSON", ".toml": "TOML", ".yaml": "YAML",
        ".yml": "YAML", ".html": "HTML", ".css": "CSS", ".swift": "Swift", ".kt": "Kotlin"}
MANIFESTS = {"package.json", "pyproject.toml", "requirements.txt", "setup.py",
             "Cargo.toml", "go.mod", "pom.xml", "build.gradle", "Gemfile",
             "composer.json", "flake.nix", "Dockerfile", "Makefile"}
LICENSE_NAMES = ("license", "licence", "copying", "notice")
ENTRY_STEMS = {"main", "index", "cli", "__main__", "app", "server", "entrypoint"}
JS_RE = re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)"
                   r"|^\s*(?:export\s+)?class\s+([A-Za-z_$][\w$]*)"
                   r"|^\s*(?:export\s+)?const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(", re.M)
TODO_RE = re.compile(r"\b(TODO|FIXME|XXX|HACK)\b[:\s]*(.*)")


def walk(root):
    files = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".git")]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                files.append((p, p.stat().st_size))
            except OSError:
                pass
    return files


def read_text(p, cap=400_000):
    try:
        return p.read_bytes()[:cap].decode("utf-8", "replace")
    except OSError:
        return ""


def py_index(p):
    try:
        tree = ast.parse(read_text(p))
    except SyntaxError:
        return [], "语法错误，未解析"
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.append(f"def {node.name} (L{node.lineno})")
        elif isinstance(node, ast.ClassDef):
            out.append(f"class {node.name} (L{node.lineno})")
    return out, ""


def js_index(p):
    out = []
    for m in JS_RE.finditer(read_text(p)):
        name = next(g for g in m.groups() if g)
        line = read_text(p)[:m.start()].count("\n") + 1
        out.append(f"{name} (L{line})")
    return out


def main():
    ap = argparse.ArgumentParser(description="扒本地代码目录，输出 Markdown 简报")
    ap.add_argument("root")
    ap.add_argument("--out")
    ap.add_argument("--max-index", type=int, default=200, help="函数/类索引最多列几条")
    args = ap.parse_args()
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        sys.exit(f"不是目录: {root}")
    files = walk(root)
    rel = lambda p: str(p.relative_to(root))
    total_bytes = sum(s for _, s in files)
    lang_count, lang_bytes = Counter(), Counter()
    for p, s in files:
        lang = LANG.get(p.suffix.lower(), "其他")
        lang_count[lang] += 1
        lang_bytes[lang] += s

    licenses, manifests, entries, todos = [], [], [], []
    index_lines, index_total = [], 0
    for p, s in files:
        low = p.name.lower()
        if any(low.startswith(n) for n in LICENSE_NAMES) and p.suffix.lower() in ("", ".md", ".txt"):
            first = next((l.strip() for l in read_text(p, 4000).splitlines() if l.strip()), "")
            licenses.append(f"- `{rel(p)}` — {first[:90]}")
        if p.name in MANIFESTS:
            extra = ""
            if p.name == "package.json":
                try:
                    j = json.loads(read_text(p))
                    extra = (f" name={j.get('name')} version={j.get('version')} "
                             f"license={j.get('license')} bin={j.get('bin')} "
                             f"deps={len(j.get('dependencies', {}))} devDeps={len(j.get('devDependencies', {}))}")
                except Exception:
                    extra = " (JSON 解析失败)"
            manifests.append(f"- `{rel(p)}`{extra}")
        if p.stem.lower() in ENTRY_STEMS and p.suffix.lower() in LANG:
            entries.append(f"- `{rel(p)}` ({s} B)")
        if p.suffix.lower() in (".py", ".ts", ".tsx", ".js", ".mjs", ".java", ".go", ".rs", ".sh", ".md"):
            for i, line in enumerate(read_text(p).splitlines(), 1):
                m = TODO_RE.search(line)
                if m and len(todos) < 30:
                    todos.append(f"- `{rel(p)}:{i}` {m.group(1)} {m.group(2).strip()[:80]}")
        if p.suffix.lower() == ".py":
            items, err = py_index(p)
            index_total += len(items)
            if items:
                index_lines.append(f"- `{rel(p)}`: " + "；".join(items[:12])
                                   + (f" …共{len(items)}" if len(items) > 12 else ""))
            elif err:
                index_lines.append(f"- `{rel(p)}`: {err}")
        elif p.suffix.lower() in (".ts", ".tsx", ".js", ".mjs", ".cjs"):
            items = js_index(p)
            index_total += len(items)
            if items:
                index_lines.append(f"- `{rel(p)}`: " + "；".join(items[:12])
                                   + (f" …共{len(items)}" if len(items) > 12 else ""))

    dir_count = Counter()
    for p, _ in files:
        parts = p.relative_to(root).parts
        dir_count[parts[0] if len(parts) > 1 else "."] += 1
    largest = sorted(files, key=lambda x: -x[1])[:10]

    L = [f"# 扒代码简报：{root.name}", "",
         f"- 路径：`{root}`（跳过 {sorted(SKIP_DIRS)} 等目录）",
         f"- 文件 {len(files)} 个，共 {total_bytes/1024:.1f} KiB；函数/类索引共 {index_total} 个",
         "", "## 许可证（先看这个，决定能不能学/能不能用）",
         *(licenses or ["- 未找到 LICENSE 文件——默认保留所有权利，只读学习、不复制"]),
         "", "## 依赖清单文件", *(manifests or ["- 无"]),
         "", "## 语言统计（文件数 / KiB）"]
    for lang, c in lang_count.most_common():
        L.append(f"- {lang}: {c} / {lang_bytes[lang]/1024:.1f}")
    L += ["", "## 目录地图（顶层）"]
    for d, c in dir_count.most_common():
        L.append(f"- `{d}/` {c} 个文件" if d != "." else f"- 根目录 {c} 个文件")
    L += ["", "## 入口候选", *(entries or ["- 未识别到 main/index/cli 类入口，看清单文件的 bin/scripts"]),
          "", "## 最大文件 Top10"]
    L += [f"- `{rel(p)}` {s/1024:.1f} KiB" for p, s in largest]
    L += ["", f"## 函数/类索引（Python 用 ast，JS/TS 正则近似；列 {min(len(index_lines), args.max_index)}/{len(index_lines)} 个文件）"]
    L += index_lines[:args.max_index] or ["- 无"]
    L += ["", "## TODO/FIXME（最多30条）", *(todos or ["- 无"]),
          "", "> 本简报由 repo_dig.py 只读生成，未执行目标目录任何代码。"]
    text = "\n".join(L) + "\n"
    if args.out:
        Path(args.out).expanduser().write_text(text, encoding="utf-8")
        print(f"wrote {args.out}: files={len(files)} bytes={total_bytes} index={index_total} todos={len(todos)}")
    else:
        print(text)


if __name__ == "__main__":
    main()
