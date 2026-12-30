#!/usr/bin/env python3
"""日志/命令输出压缩（可逆）。

方法蒸馏自 2026 GitHub 热榜 RTK / Caveman 的「输入压缩」思路，
原创实现：不学原始人腔调，只压缩喂给 AI 的输入，且必须可逆——
默认把原文件另存为 <原文件>.orig 并在输出头记录 sha256，
或用 --embed 把原文 gzip+base64 嵌进输出尾部，单文件自带恢复信息。
只用 Python 标准库。

压缩手段（全部有损，但原文可恢复）：
  - 去 ANSI 颜色码、行尾空白
  - \\r 进度刷新只留最后一段；连续进度条行折叠
  - 行首完整时间戳（日期时间/HH:MM:SS）剥离
  - 连续重复行折叠为 [xN]；仅数字不同的相似行折叠首尾
  - 超长行截断保留首尾；错误行（error/失败/异常等）豁免折叠与截断（有更高上限）
  - 连续空行折叠
"""
import argparse
import base64
import gzip
import hashlib
import re
import shutil
import sys
from pathlib import Path

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
TS_RE = re.compile(
    r"^\[?\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?\]?\s*"
    r"|^\[?\d{2}:\d{2}:\d{2}(\.\d+)?\]?\s+"
)
# 强信号全行有效；弱信号只认行首 80 字，避免正文里提到「失败」就整行豁免
ERROR_STRONG_RE = re.compile(r"traceback|exception|fatal|panic", re.I)
ERROR_WEAK_RE = re.compile(r"error|failed|failure|错误|失败|异常|报错", re.I)
PROGRESS_RE = re.compile(
    r"(\d{1,3}(\.\d+)?\s*%|[█▓▒░#=]{4,}|^\s*\d+\s*/\s*\d+\s)"
)
DIGITS_RE = re.compile(r"\d+(\.\d+)?")


def is_error(line):
    return bool(ERROR_STRONG_RE.search(line)
                or ERROR_WEAK_RE.search(line[:80]))


def template_of(line):
    return DIGITS_RE.sub("#", line)


def truncate(line, max_len):
    if len(line) <= max_len:
        return line, 0
    head = int(max_len * 0.62)
    tail = max_len - head - 24
    cut = len(line) - head - tail
    return f"{line[:head]}…[truncated {cut} chars]…{line[-tail:]}", cut


def compress_text(text, max_line=240, error_max_line=1200):
    stats = {
        "ansi_stripped": 0, "cr_segments_dropped": 0, "timestamps_stripped": 0,
        "progress_folded": 0, "dup_folded": 0, "similar_folded": 0,
        "blank_folded": 0, "lines_truncated": 0, "chars_truncated": 0,
        "error_lines_kept": 0,
    }
    raw_lines = text.split("\n")
    lines = []
    for raw in raw_lines:
        if "\r" in raw:
            parts = [p for p in raw.split("\r") if p.strip()]
            stats["cr_segments_dropped"] += max(0, len(parts) - 1)
            raw = parts[-1] if parts else ""
        cleaned, n = ANSI_RE.subn("", raw)
        stats["ansi_stripped"] += n
        cleaned = cleaned.rstrip()
        if not is_error(cleaned):
            stripped, n = TS_RE.subn("", cleaned, count=1)
            if n:
                stats["timestamps_stripped"] += 1
                cleaned = stripped
        lines.append(cleaned)

    out = []

    def emit(line):
        limit = error_max_line if is_error(line) else max_line
        if is_error(line):
            stats["error_lines_kept"] += 1
        new, cut = truncate(line, limit)
        if cut:
            stats["lines_truncated"] += 1
            stats["chars_truncated"] += cut
        out.append(new)

    i = 0
    while i < len(lines):
        line = lines[i]
        # 空行组
        if line == "":
            j = i
            while j < len(lines) and lines[j] == "":
                j += 1
            n = j - i
            if n > 2:
                stats["blank_folded"] += n - 1
                out.append(f"[blank x{n}]")
            else:
                out.extend([""] * n)
            i = j
            continue
        # 错误行永不折叠
        if is_error(line):
            emit(line)
            i += 1
            continue
        # 进度条组：连续进度行只留最后一行
        if PROGRESS_RE.search(line):
            j = i
            while (j < len(lines) and lines[j] and not is_error(lines[j])
                   and PROGRESS_RE.search(lines[j])):
                j += 1
            if j - i >= 3:
                stats["progress_folded"] += (j - i) - 1
                out.append(f"[progress folded {j - i - 1} lines]")
                emit(lines[j - 1])
                i = j
                continue
        # 同模板组（完全相同或仅数字不同）
        tmpl = template_of(line)
        j = i + 1
        while (j < len(lines) and lines[j] and not is_error(lines[j])
               and template_of(lines[j]) == tmpl):
            j += 1
        group = lines[i:j]
        if len(group) == 1:
            emit(line)
        elif len(set(group)) == 1:
            stats["dup_folded"] += len(group) - 1
            emit(line)
            out.append(f"[repeated x{len(group)}]")
        elif len(group) >= 3:
            stats["similar_folded"] += len(group) - 2
            emit(group[0])
            out.append(f"[folded {len(group) - 2} similar lines]")
            emit(group[-1])
        else:
            for g in group:
                emit(g)
        i = j

    return "\n".join(out), stats


def build_header(orig_path, orig_bytes, sha, stats, keep_path, embed):
    parts = [
        "#logcompress v1",
        f"# orig={orig_path} bytes={orig_bytes} sha256={sha}",
    ]
    if keep_path:
        parts.append(f"# orig_saved={keep_path}")
    if embed:
        parts.append("# orig_embedded=base64-gzip-at-tail")
    active = {k: v for k, v in stats.items() if v}
    parts.append(f"# stats={active}")
    parts.append("# restore: log_compress.py --restore <this-file> [-o OUT]")
    return "\n".join(parts) + "\n"


def do_compress(args):
    if args.input == "-":
        data = sys.stdin.buffer.read()
        orig_path = "<stdin>"
        keep_path = None
    else:
        src = Path(args.input)
        if not src.is_file():
            print(f"输入不存在: {src}", file=sys.stderr)
            return 2
        data = src.read_bytes()
        orig_path = str(src.resolve())
        keep_path = None
        if not args.no_keep:
            keep = Path(str(src) + ".orig")
            if keep.exists() and hashlib.sha256(keep.read_bytes()).hexdigest() != \
                    hashlib.sha256(data).hexdigest() and not args.force:
                print(f"{keep} 已存在且内容不同，拒绝覆盖（加 --force 覆盖）",
                      file=sys.stderr)
                return 2
            shutil.copyfile(src, keep)
            keep_path = str(keep.resolve())

    sha = hashlib.sha256(data).hexdigest()
    text = data.decode("utf-8", errors="replace")
    body, stats = compress_text(text, args.max_line, args.error_max_line)
    header = build_header(orig_path, len(data), sha, stats, keep_path, args.embed)
    result = header + body
    if args.embed:
        blob = base64.b64encode(gzip.compress(data)).decode()
        wrapped = "\n".join("# " + blob[i:i + 100]
                            for i in range(0, len(blob), 100))
        result += f"\n#logcompress-embed-begin\n{wrapped}\n#logcompress-embed-end\n"

    out_bytes = len(result.encode("utf-8"))
    if args.output:
        Path(args.output).write_text(result, encoding="utf-8")
    else:
        sys.stdout.write(result)
    ratio = out_bytes / len(data) if data else 0
    print(f"压缩: {len(data)} -> {out_bytes} 字节"
          f"（保留 {ratio:.1%}，省 {1 - ratio:.1%}） stats={ {k: v for k, v in stats.items() if v} }",
          file=sys.stderr)
    if keep_path:
        print(f"原文另存: {keep_path}", file=sys.stderr)
    return 0


def parse_header(text):
    meta = {}
    for line in text.splitlines()[:10]:
        m = re.match(r"#\s*(\w+)=(\S+)", line)
        if m:
            meta[m.group(1)] = m.group(2)
        m = re.match(r"# orig=(\S+) bytes=(\d+) sha256=([0-9a-f]+)", line)
        if m:
            meta["orig"], meta["bytes"], meta["sha256"] = m.groups()
    return meta


def do_restore(args):
    comp = Path(args.restore)
    if not comp.is_file():
        print(f"压缩文件不存在: {comp}", file=sys.stderr)
        return 2
    text = comp.read_text(encoding="utf-8", errors="replace")
    meta = parse_header(text)
    data = None

    m = re.search(r"#logcompress-embed-begin\n(.*?)#logcompress-embed-end",
                  text, re.S)
    if m:
        blob = "".join(line.lstrip("# ").strip()
                       for line in m.group(1).splitlines())
        data = gzip.decompress(base64.b64decode(blob))
        source = "embedded"
    elif meta.get("orig_saved") and Path(meta["orig_saved"]).is_file():
        data = Path(meta["orig_saved"]).read_bytes()
        source = meta["orig_saved"]
    else:
        print("恢复失败：无嵌入原文，且另存的 .orig 不存在"
              f"（header 记录: {meta.get('orig_saved', '无')}）", file=sys.stderr)
        return 1

    sha = hashlib.sha256(data).hexdigest()
    if meta.get("sha256") and sha != meta["sha256"]:
        print(f"恢复失败：sha256 不匹配（期望 {meta['sha256']}，实际 {sha}）",
              file=sys.stderr)
        return 1

    dest = Path(args.output) if args.output else Path(meta.get("orig", "restored.out"))
    if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() != sha \
            and not args.force:
        print(f"{dest} 已存在且内容不同，拒绝覆盖（加 --force 或用 -o 指定别处）",
              file=sys.stderr)
        return 2
    dest.write_bytes(data)
    print(f"已恢复 {len(data)} 字节 -> {dest}（来源 {source}，sha256 校验通过）",
          file=sys.stderr)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="日志/命令输出可逆压缩")
    ap.add_argument("input", nargs="?", help="输入文件，- 表示 stdin")
    ap.add_argument("-o", "--output", help="输出文件（默认 stdout）")
    ap.add_argument("--max-line", type=int, default=240, help="普通行截断上限（字符）")
    ap.add_argument("--error-max-line", type=int, default=1200,
                    help="错误行截断上限（字符）")
    ap.add_argument("--no-keep", action="store_true",
                    help="不另存 .orig（此时除非 --embed，否则不可逆）")
    ap.add_argument("--embed", action="store_true",
                    help="把原文 gzip+base64 嵌进输出尾部（单文件可逆，但输出变大）")
    ap.add_argument("--force", action="store_true", help="允许覆盖已存在的 .orig/恢复目标")
    ap.add_argument("--restore", metavar="COMPRESSED", help="从压缩文件恢复原文")
    args = ap.parse_args(argv)

    if args.restore:
        return do_restore(args)
    if not args.input:
        ap.error("需要输入文件，或用 --restore 恢复")
    return do_compress(args)


if __name__ == "__main__":
    sys.exit(main())
