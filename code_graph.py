#!/usr/bin/env python3
"""代码结构图：AST 解析 Python 目录，输出模块/类/函数/调用关系 JSON + HTML 图。

方法蒸馏自 2026 GitHub 热榜 Graphify / Archify 的「先建图再读代码」思路，
原创迷你实现：只用标准库 ast，不装原版。用途是改代码前先看影响范围、
给 AI 喂结构而不是整仓源码，省 token。HTML 无任何外部依赖，离线可开。
"""
import argparse
import ast
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path


def module_name(root, path):
    rel = path.relative_to(root)
    parts = list(rel.parts)
    parts[-1] = parts[-1][:-3]  # 去 .py
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts) if parts else root.name


def collect(root):
    nodes = {}          # id -> node dict
    edges = Counter()   # (source, target, kind) -> weight
    unresolved_calls = Counter()
    ambiguous_calls = Counter()
    parse_errors = []

    files = sorted(p for p in root.rglob("*.py")
                   if "__pycache__" not in p.parts
                   and not any(part.startswith(".") for part in p.parts))
    modules = {}        # module name -> node id
    trees = {}

    for path in files:
        mod = module_name(root, path)
        modules[mod] = mod
        nodes[mod] = {
            "id": mod, "type": "module", "name": mod.rsplit(".", 1)[-1],
            "module": mod, "file": str(path.relative_to(root)), "line": 1,
        }
        try:
            trees[path] = ast.parse(path.read_text(encoding="utf-8",
                                                   errors="replace"))
        except SyntaxError as e:
            parse_errors.append(f"{path.relative_to(root)}: {e}")

    # 第一遍：定义节点 + defines 边，并登记可调用名字
    callable_by_name = defaultdict(list)  # simple name -> [node id]
    # caller 上下文：(path, node) -> 所属节点 id，供第二遍找调用
    scopes = []  # (module, owner_id, ast node to scan for calls)

    def walk_defs(mod, owner_id, body, prefix):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                nid = f"{mod}:{prefix}{node.name}"
                nodes[nid] = {
                    "id": nid, "type": "function", "name": node.name,
                    "module": mod, "file": nodes[mod]["file"],
                    "line": node.lineno,
                    "loc": (node.end_lineno or node.lineno) - node.lineno + 1,
                }
                edges[(owner_id, nid, "defines")] += 1
                callable_by_name[node.name].append(nid)
                scopes.append((mod, nid, node))
                walk_defs(mod, nid, node.body, f"{prefix}{node.name}.")
            elif isinstance(node, ast.ClassDef):
                nid = f"{mod}:{prefix}{node.name}"
                nodes[nid] = {
                    "id": nid, "type": "class", "name": node.name,
                    "module": mod, "file": nodes[mod]["file"],
                    "line": node.lineno,
                    "loc": (node.end_lineno or node.lineno) - node.lineno + 1,
                }
                edges[(owner_id, nid, "defines")] += 1
                walk_defs(mod, nid, node.body, f"{prefix}{node.name}.")

    for path, tree in trees.items():
        mod = module_name(root, path)
        scopes.append((mod, mod, tree))  # 模块级代码也算调用方
        walk_defs(mod, mod, tree.body, "")

    # 第二遍：imports 边
    for path, tree in trees.items():
        mod = module_name(root, path)
        for node in ast.walk(tree):
            targets = []
            if isinstance(node, ast.Import):
                targets = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    targets = [f"{node.module}.{a.name}" for a in node.names]
                    targets.append(node.module)
            for t in targets:
                # 逐级缩短匹配项目内模块
                cand = t
                while cand and cand not in modules:
                    cand = cand.rpartition(".")[0]
                if cand:
                    if cand != mod:
                        edges[(mod, cand, "imports")] += 1
                else:
                    ext = "ext:" + t.split(".")[0]
                    if ext not in nodes:
                        nodes[ext] = {
                            "id": ext, "type": "external",
                            "name": t.split(".")[0], "module": "",
                            "file": "", "line": 0,
                        }
                    edges[(mod, ext, "imports")] += 1

    # 第三遍：calls 边（按简单名解析，同模块优先）
    def scan_calls(scope_node):
        """只扫本作用域的调用，不穿透嵌套函数/类（它们有自己的作用域）。"""
        stack = list(ast.iter_child_nodes(scope_node))
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef)):
                continue
            yield node
            stack.extend(ast.iter_child_nodes(node))

    for mod, owner_id, scope_node in scopes:
        for node in scan_calls(scope_node):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                name = node.func.id
            elif isinstance(node.func, ast.Attribute):
                # 属性调用只认 self./cls. 方法和项目内模块.函数，
                # 否则 dict.get() 之类会误连到同名本地函数
                recv = node.func.value
                if isinstance(recv, ast.Name) and recv.id in ("self", "cls"):
                    name = node.func.attr
                elif isinstance(recv, ast.Name):
                    target_mod = next(
                        (m for m in modules
                         if m.rsplit(".", 1)[-1] == recv.id), None)
                    tid = f"{target_mod}:{node.func.attr}" if target_mod else None
                    if tid and tid in nodes:
                        if tid != owner_id:
                            edges[(owner_id, tid, "calls")] += 1
                    else:
                        unresolved_calls[node.func.attr] += 1
                    continue
                else:
                    unresolved_calls[node.func.attr] += 1
                    continue
            else:
                continue
            cands = callable_by_name.get(name, [])
            if not cands:
                unresolved_calls[name] += 1
                continue
            same_mod = [c for c in cands if nodes[c]["module"] == mod]
            if len(same_mod) == 1:
                target = same_mod[0]
            elif len(cands) == 1:
                target = cands[0]
            elif same_mod:
                ambiguous_calls[name] += 1
                continue
            else:
                ambiguous_calls[name] += 1
                continue
            if target != owner_id:
                edges[(owner_id, target, "calls")] += 1

    node_list = sorted(nodes.values(),
                       key=lambda n: (n["type"], n["module"], n["line"], n["id"]))
    edge_list = [{"source": s, "target": t, "kind": k, "weight": w}
                 for (s, t, k), w in sorted(edges.items())]
    stats = {
        "files": len(files),
        "nodes": len(node_list),
        "edges": len(edge_list),
        "nodes_by_type": dict(Counter(n["type"] for n in node_list)),
        "edges_by_kind": dict(Counter(e["kind"] for e in edge_list)),
        "unresolved_call_names": len(unresolved_calls),
        "unresolved_call_sites": sum(unresolved_calls.values()),
        "ambiguous_call_sites": sum(ambiguous_calls.values()),
        "parse_errors": parse_errors,
    }
    return {"root": str(root), "stats": stats,
            "nodes": node_list, "edges": edge_list}


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>代码结构图 · __TITLE__</title>
<style>
 body{font-family:"Noto Sans SC",system-ui,sans-serif;margin:0;background:#faf8f2;color:#1a1a18}
 header{padding:16px 20px;border-bottom:1px solid #d9d6cc;display:flex;gap:16px;flex-wrap:wrap;align-items:center}
 h1{font-size:18px;margin:0}
 .stats{color:#4d4d47;font-size:13px}
 input{font:inherit;font-size:14px;padding:6px 10px;border:1px solid #b9b4a4;border-radius:4px;background:#fff}
 .legend{font-size:13px;color:#4d4d47}
 .dot{display:inline-block;width:10px;height:10px;border-radius:50%;margin:0 4px 0 12px;vertical-align:-1px}
 #wrap{display:flex}
 #graph{flex:1;min-width:0}
 #panel{width:260px;border-left:1px solid #d9d6cc;padding:16px;font-size:14px;line-height:1.7}
 #panel h2{font-size:16px;margin:0 0 8px;word-break:break-all}
 svg{width:100%;height:calc(100vh - 73px);display:block}
 .edge{stroke:#b9b4a4;stroke-width:1;opacity:.55}
 .edge.calls{stroke:#9a3b26;opacity:.75}
 .edge.imports{stroke:#2e5e4e;stroke-dasharray:4 3;opacity:.7}
 .node{cursor:pointer}
 .node text{font-size:11px;fill:#1a1a18;pointer-events:none}
 .dim{opacity:.12}
 @media(max-width:700px){#panel{display:none}}
</style></head><body>
<header>
 <h1>代码结构图 · __TITLE__</h1>
 <span class="stats">__STATS__</span>
 <input id="q" type="search" placeholder="搜索节点名…" aria-label="搜索节点">
 <span class="legend">
  <span class="dot" style="background:#2e5e4e"></span>模块
  <span class="dot" style="background:#b07d2b"></span>类
  <span class="dot" style="background:#9a3b26"></span>函数
  <span class="dot" style="background:#8a877c"></span>外部依赖
 </span>
</header>
<div id="wrap">
 <div id="graph"><svg id="svg" role="img" aria-label="代码结构图"></svg></div>
 <aside id="panel"><h2>点一个节点</h2><p>看它定义在哪、被谁调用、调用了谁。红线=调用，绿虚线=导入，灰线=定义。</p></aside>
</div>
<script>
const DATA = __DATA__;
const COLORS = {module:"#2e5e4e", class:"#b07d2b", function:"#9a3b26", external:"#8a877c"};
const R = {module:11, class:8, function:6, external:7};
const nodes = DATA.nodes.map((n,i)=>({...n,
  x: 480 + 360*Math.cos(i*2.39996), y: 340 + 260*Math.sin(i*2.39996), vx:0, vy:0}));
const byId = Object.fromEntries(nodes.map(n=>[n.id,n]));
const edges = DATA.edges.filter(e=>byId[e.source]&&byId[e.target]);
// 简单力导向：固定步数同步跑完，位置确定性可复现
for(let step=0; step<260; step++){
  for(let i=0;i<nodes.length;i++)for(let j=i+1;j<nodes.length;j++){
    const a=nodes[i],b=nodes[j];let dx=a.x-b.x,dy=a.y-b.y;
    let d2=dx*dx+dy*dy+40, f=2600/d2;
    a.vx+=dx*f;a.vy+=dy*f;b.vx-=dx*f;b.vy-=dy*f;
  }
  for(const e of edges){
    const a=byId[e.source],b=byId[e.target];
    let dx=b.x-a.x,dy=b.y-a.y,d=Math.hypot(dx,dy)||1,f=(d-110)*0.012;
    a.vx+=dx/d*f*d*0.02;a.vy+=dy/d*f*d*0.02;b.vx-=dx/d*f*d*0.02;b.vy-=dy/d*f*d*0.02;
  }
  for(const n of nodes){
    n.vx+=(480-n.x)*0.004;n.vy+=(340-n.y)*0.004;
    n.x+=Math.max(-14,Math.min(14,n.vx));n.y+=Math.max(-14,Math.min(14,n.vy));
    n.vx*=0.82;n.vy*=0.82;
  }
}
const svg=document.getElementById("svg");
const NS="http://www.w3.org/2000/svg";
svg.setAttribute("viewBox","0 0 960 680");
const edgeEls=edges.map(e=>{
  const l=document.createElementNS(NS,"line");
  const a=byId[e.source],b=byId[e.target];
  l.setAttribute("x1",a.x);l.setAttribute("y1",a.y);
  l.setAttribute("x2",b.x);l.setAttribute("y2",b.y);
  l.setAttribute("class","edge "+e.kind);
  l.dataset.s=e.source;l.dataset.t=e.target;
  svg.appendChild(l);return l;
});
const nodeEls=nodes.map(n=>{
  const g=document.createElementNS(NS,"g");
  g.setAttribute("class","node");g.dataset.id=n.id;
  const c=document.createElementNS(NS,"circle");
  c.setAttribute("cx",n.x);c.setAttribute("cy",n.y);
  c.setAttribute("r",R[n.type]||6);c.setAttribute("fill",COLORS[n.type]||"#333");
  const t=document.createElementNS(NS,"text");
  t.setAttribute("x",n.x+R[n.type]+3);t.setAttribute("y",n.y+4);
  t.textContent=n.name;
  const title=document.createElementNS(NS,"title");
  title.textContent=n.id;
  g.append(c,t,title);svg.appendChild(g);
  g.addEventListener("click",()=>select(n.id));
  return g;
});
function neighbors(id){
  const s=new Set([id]);
  for(const e of edges){if(e.source===id)s.add(e.target);if(e.target===id)s.add(e.source);}
  return s;
}
function select(id){
  const keep=neighbors(id), n=byId[id];
  nodeEls.forEach(g=>g.classList.toggle("dim",!keep.has(g.dataset.id)));
  edgeEls.forEach(l=>l.classList.toggle("dim",!(l.dataset.s===id||l.dataset.t===id)));
  const rel=(kind,dir)=>edges.filter(e=>e.kind===kind&&(dir==="out"?e.source===id:e.target===id))
    .map(e=>dir==="out"?e.target:e.source);
  const list=(label,arr)=>arr.length?`<p><b>${label}</b><br>${arr.join("<br>")}</p>`:"";
  document.getElementById("panel").innerHTML =
    `<h2>${n.id}</h2><p>类型：${n.type}`+
    (n.file?`<br>位置：${n.file}:${n.line}`:"")+
    (n.loc?`<br>行数：${n.loc}`:"")+`</p>`+
    list("调用了",rel("calls","out"))+list("被调用",rel("calls","in"))+
    list("导入",rel("imports","out"))+list("定义了",rel("defines","out"));
}
document.getElementById("q").addEventListener("input",ev=>{
  const q=ev.target.value.trim().toLowerCase();
  if(!q){nodeEls.forEach(g=>g.classList.remove("dim"));
         edgeEls.forEach(l=>l.classList.remove("dim"));return;}
  const hit=nodes.filter(n=>n.id.toLowerCase().includes(q));
  const keep=new Set(hit.map(n=>n.id));
  nodeEls.forEach(g=>g.classList.toggle("dim",!keep.has(g.dataset.id)));
  edgeEls.forEach(l=>l.classList.add("dim"));
  if(hit.length===1)select(hit[0].id);
});
</script></body></html>
"""


def render_html(graph, title):
    s = graph["stats"]
    stats = (f"{s['files']} 个文件 · {s['nodes']} 节点 · {s['edges']} 边"
             f"（调用 {s['edges_by_kind'].get('calls', 0)} / "
             f"导入 {s['edges_by_kind'].get('imports', 0)} / "
             f"定义 {s['edges_by_kind'].get('defines', 0)}）")
    data = json.dumps(graph, ensure_ascii=False).replace("</", "<\\/")
    return (HTML_TEMPLATE.replace("__TITLE__", title)
            .replace("__STATS__", stats)
            .replace("__DATA__", data))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Python 代码结构图（JSON + HTML）")
    ap.add_argument("root", help="要解析的 Python 目录（或单个 .py 文件的父目录）")
    ap.add_argument("--out-dir", default=".", help="输出目录（默认当前目录）")
    ap.add_argument("--name", default="code_graph", help="输出文件名前缀")
    args = ap.parse_args(argv)

    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        print(f"目录不存在: {root}", file=sys.stderr)
        return 2
    graph = collect(root)
    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / f"{args.name}.json"
    html_path = out / f"{args.name}.html"
    json_path.write_text(json.dumps(graph, ensure_ascii=False, indent=1),
                         encoding="utf-8")
    html_path.write_text(render_html(graph, root.name), encoding="utf-8")

    s = graph["stats"]
    print(f"解析 {s['files']} 个 .py 文件: {s['nodes']} 节点 {s['nodes_by_type']}, "
          f"{s['edges']} 边 {s['edges_by_kind']}")
    print(f"未解析调用: {s['unresolved_call_sites']} 处"
          f"（{s['unresolved_call_names']} 个名字，多为标准库/第三方）；"
          f"重名歧义跳过: {s['ambiguous_call_sites']} 处")
    if s["parse_errors"]:
        print("解析失败:", *s["parse_errors"], sep="\n  ")
    print(f"JSON: {json_path}\nHTML: {html_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
