#!/usr/bin/env python3
"""AI 味确定性检测：扫描 HTML/CSS，命中清单 + 分数。

原创实现，方法蒸馏自 2026 GitHub 热榜里的设计类技能思路
(UI UX Pro Max / Taste / Impeccable / awesome-design-md)，
规则按做网站与网页应用的实际场景重写，不复制任何外部仓库文本或代码。
只用 Python 标准库。分数越高 AI 味越重；它是门禁信号，不是审美判决。
"""
import argparse
import json
import re
import sys
from pathlib import Path

EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]"
)
SPARKLE_RE = re.compile("[✨🚀💡🎯🔥⭐🌟💎🎉👑]")
HEX_RE = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


def line_no(text, pos):
    return text.count("\n", 0, pos) + 1


def snippet(text, pos, width=90):
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    if end == -1:
        end = len(text)
    s = text[start:end].strip()
    return s[:width] + ("…" if len(s) > width else "")


def find_all(pattern, text, flags=0):
    return list(re.finditer(pattern, text, flags))


def hex_rgb(h):
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def luminance(rgb):
    def f(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (f(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def saturation(rgb):
    mx, mn = max(rgb), min(rgb)
    return 0.0 if mx == 0 else (mx - mn) / mx


def hue_family(rgb):
    r, g, b = rgb
    mx, mn = max(rgb), min(rgb)
    if mx == mn:
        return "gray"
    d = mx - mn
    if mx == r:
        h = (60 * ((g - b) / d) + 360) % 360
    elif mx == g:
        h = 60 * ((b - r) / d) + 120
    else:
        h = 60 * ((r - g) / d) + 240
    names = ["red", "orange", "yellow", "green", "cyan", "blue", "purple", "pink"]
    return names[int((h + 22.5) // 45) % 8]


class Hit:
    def __init__(self, rule_id, name, weight, count, evidence, fix):
        self.rule_id = rule_id
        self.name = name
        self.weight = weight
        self.count = count
        self.evidence = evidence
        self.fix = fix
        # 同一规则命中越多分越高，但封顶，避免单项刷爆总分
        self.points = round(weight * (1 + 0.35 * min(count - 1, 4)), 1)

    def as_dict(self):
        return {
            "rule": self.rule_id, "name": self.name, "count": self.count,
            "points": self.points, "evidence": self.evidence, "fix": self.fix,
        }


def check_text(raw, filename):
    """对单个文件文本跑全部规则，返回 Hit 列表。"""
    hits = []
    # 文案类规则只看可见文本：去掉 script/style 块再剥标签
    no_script = re.sub(r"<script\b.*?</script>", "", raw, flags=re.S | re.I)
    visible = re.sub(r"<style\b.*?</style>", "", no_script, flags=re.S | re.I)
    visible = re.sub(r"<[^>]+>", " ", visible)
    css = raw  # CSS 规则直接扫全文（style 块与 .css 文件都覆盖）

    def add(rule_id, name, weight, matches, text_for_evidence, fix):
        if matches:
            m = matches[0]
            ev = f"{filename}:{line_no(text_for_evidence, m.start())} {snippet(text_for_evidence, m.start())}"
            hits.append(Hit(rule_id, name, weight, len(matches), ev, fix))

    # 1 紫蓝渐变滥用
    purple_blue = r"(#[0-9a-fA-F]{6}|purple|violet|indigo|fuchsia)"
    grads = []
    for m in find_all(r"(linear|radial)-gradient\([^)]*\)", css, re.I):
        seg = m.group(0).lower()
        named = re.search(r"purple|violet|indigo|fuchsia", seg)
        purple_hex = False
        for hm in HEX_RE.finditer(seg):
            rgb = hex_rgb(hm.group(1))
            if hue_family(rgb) in ("purple", "blue", "pink") and saturation(rgb) > 0.35:
                purple_hex = True
        if named or purple_hex:
            grads.append(m)
    add("purple-blue-gradient", "紫蓝渐变（AI 默认配色）", 10, grads, css,
        "换成与内容有关的单色/双色，渐变只在有理由时用")

    # 2 渐变文字
    add("gradient-text", "background-clip 渐变文字", 8,
        find_all(r"background-clip\s*:\s*text", css, re.I), css,
        "标题用实色，靠字号字重拉层次")

    # 3 emoji 当图标
    emoji_lines = [m for m in EMOJI_RE.finditer(visible)]
    if len(emoji_lines) >= 2:
        hits.append(Hit("emoji-as-icon", "emoji 当图标/装饰", 8, len(emoji_lines),
                        f"{filename} 可见文本含 {len(emoji_lines)} 个 emoji",
                        "换成 inline SVG 图标或干脆不用图标"))

    # 4 ✨🚀 类闪亮 emoji（强信号，单独计）
    add("sparkle-emoji", "✨🚀💡 类闪亮 emoji", 6,
        list(SPARKLE_RE.finditer(visible)), visible,
        "删掉；功能靠文案说清，不靠闪光符号")

    # 5 千篇一律卡片：大圆角 + 阴影成对反复出现
    radius = find_all(r"border-radius\s*:\s*(1[2-9]|2[0-9])px", css, re.I)
    shadows = find_all(r"box-shadow\s*:", css, re.I)
    if len(radius) >= 2 and len(shadows) >= 2:
        hits.append(Hit("generic-card", "大圆角+阴影卡片套餐反复出现", 8,
                        min(len(radius), len(shadows)),
                        f"{filename} border-radius 12-29px ×{len(radius)}，box-shadow ×{len(shadows)}",
                        "圆角/阴影只给真正需要浮起的元素，其余用边框和留白分层"))

    # 6 占位文案
    add("placeholder-copy", "Lorem/占位文案未替换", 10,
        find_all(r"lorem ipsum|your text here|placeholder text|示例文本|占位文本",
                 visible, re.I), visible,
        "换成真实内容；没内容就删区块，不要留占位")

    # 7 通用 CTA 文案
    add("generic-cta", "通用 CTA 文案（Get Started 类）", 6,
        find_all(r"get started|learn more|sign up free|start free trial|"
                 r"开启[^。]{0,8}之旅|立即开启|免费试用", visible, re.I), visible,
        "按钮写清点了会发生什么，如「看今日 A 榜」")

    # 8 夸张营销词
    add("hype-copy", "夸张营销词（革命性/无缝/一站式类）", 6,
        find_all(r"革命性|颠覆|无缝|一站式|赋能|revolutionary|seamless|"
                 r"cutting-edge|supercharge|game-changer", visible, re.I), visible,
        "换成具体数字和事实，形容词越少越可信")

    # 9 三列功能卡网格
    three_col = find_all(r"grid-template-columns\s*:\s*repeat\(\s*3\s*,", css, re.I)
    card_classes = find_all(r"class\s*=\s*\"[^\"]*(feature|card)[^\"]*\"", raw, re.I)
    if three_col and len(card_classes) >= 3:
        hits.append(Hit("three-col-features", "三列等宽功能卡网格", 7,
                        len(card_classes),
                        f"{filename} repeat(3,…) 网格 + {len(card_classes)} 个 card/feature 元素",
                        "内容不对称就别等宽三列；先排信息层级再定网格"))

    # 10 毛玻璃滥用
    add("glassmorphism", "backdrop-filter 毛玻璃", 5,
        find_all(r"backdrop-filter\s*:\s*blur", css, re.I), css,
        "毛玻璃只在叠在图片/地图上时用，普通卡片用实色")

    # 11 低对比度风险：浅灰文字色
    light_text = []
    for m in find_all(r"(?<![-\w])color\s*:\s*(#[0-9a-fA-F]{3,6})", css, re.I):
        rgb = hex_rgb(m.group(1)[1:])
        # 近白色多半是深底上的白字，不算浅灰；只抓中浅灰
        if 0.32 < luminance(rgb) <= 0.85 and saturation(rgb) < 0.25:
            light_text.append(m)
    add("low-contrast-text", "浅灰文字（对比度风险）", 8, light_text, css,
        "正文/次要文字加深到对比度 ≥4.5:1（白底约 #595959 以深）")

    # 12 小字号+灰字组合（同一规则块内）
    tiny_gray = []
    for m in find_all(r"\{[^}]*\}", css):
        block = m.group(0)
        size = re.search(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", block)
        color = re.search(r"(?<![-\w])color\s*:\s*(#[0-9a-fA-F]{3,6})", block)
        if size and float(size.group(1)) <= 12 and color:
            rgb = hex_rgb(color.group(1)[1:])
            if 0.18 < luminance(rgb) <= 0.85 and saturation(rgb) < 0.3:
                tiny_gray.append(m)
    add("tiny-gray-text", "≤12px 灰色小字", 5, tiny_gray, css,
        "次要信息也别小于 12px 且别用浅灰，二选一放宽")

    # 13 胶囊按钮到处都是
    pills = find_all(r"border-radius\s*:\s*(9999px|999px|50px|100px)", css, re.I)
    if len(pills) >= 2:
        hits.append(Hit("pill-everywhere", "胶囊圆角到处都是", 4, len(pills),
                        f"{filename} 大圆角声明 ×{len(pills)}",
                        "胶囊形只留给标签/开关，主按钮用克制圆角"))

    # 14 只有 Inter/默认字体
    families = find_all(r"font-family\s*:\s*([^;}]+)", css, re.I)
    if families:
        joined = " ".join(m.group(1) for m in families).lower()
        distinctive = re.search(
            r"(?<!sans-)serif|georgia|noto|songti|pingfang|microsoft yahei|"
            r"playfair|merriweather|source han|lxgw|zcool|ma shan", joined)
        if "inter" in joined and not distinctive:
            hits.append(Hit("inter-only", "全站只有 Inter 默认字体", 5, len(families),
                            f"{filename} font-family 只见 Inter/系统栈",
                            "标题或数字换一款有性格的字体，中文考虑思源宋体/黑体分工"))

    # 15 一切居中
    centers = find_all(r"text-align\s*:\s*center", css, re.I)
    aligns = find_all(r"text-align\s*:", css, re.I)
    if len(centers) >= 4 or (aligns and len(centers) >= 3 and len(centers) / len(aligns) > 0.6):
        hits.append(Hit("center-everything", "一切居中对齐", 5, len(centers),
                        f"{filename} text-align:center ×{len(centers)}",
                        "正文和列表左对齐，居中只给标题/短句"))

    # 16 通用区块标题
    headings = find_all(r"<h[1-3][^>]*>(.*?)</h[1-3]>", raw, re.I | re.S)
    generic_h = [m for m in headings if re.search(
        r"功能特点|核心功能|为什么选择我们|用户评价|客户评价|features|testimonials|why choose us",
        re.sub(r"<[^>]+>", "", m.group(1)), re.I)]
    add("generic-headings", "通用区块标题（功能特点/为什么选择我们）", 6,
        generic_h, raw, "标题写具体内容，如「今天扫了 5584 只，A 榜 44 只」")

    # 17 编造感数据
    add("fake-stats", "编造感数据（10k+用户/99.9%类）", 7,
        find_all(r"\d+(\.\d+)?\s*[kK万]?\s*\+\s*(users|用户|客户|customers)|99\.9\s*%|"
                 r"\d{4,}\s*\+\s*(用户|客户)", visible, re.I), visible,
        "没真实数据就别放数据墙；有就写来源和日期")

    # 18 星级符号墙
    add("star-wall", "★★★★★ 星级符号墙", 4,
        find_all(r"[★☆]{4,}", visible), visible,
        "评价用真实引言+出处，不用星星凑数")

    # 19 阴影到处都是
    if len(shadows) >= 6:
        hits.append(Hit("shadow-everywhere", "box-shadow 滥用", 4, len(shadows),
                        f"{filename} box-shadow ×{len(shadows)}",
                        "阴影只给浮层/悬停态，静态层级靠边框与底色"))

    # 20 彩虹配色：高饱和色相家族过多
    fams = {}
    for hm in HEX_RE.finditer(css):
        rgb = hex_rgb(hm.group(1))
        if saturation(rgb) > 0.45 and 0.05 < luminance(rgb) < 0.85:
            fams.setdefault(hue_family(rgb), hm.group(0))
    fams.pop("gray", None)
    if len(fams) >= 5:
        hits.append(Hit("rainbow-accents", "高饱和色相过多（彩虹配色）", 6, len(fams),
                        f"{filename} 色相家族 {sorted(fams)}",
                        "收敛到 1 主色 + 1 强调色，其余用中性色"))

    # 21 有可交互元素但无 focus 样式
    interactive = find_all(r"<(button|a|input|select|textarea)\b", raw, re.I)
    if interactive and not re.search(r":focus", css):
        hits.append(Hit("no-focus-style", "无 :focus 样式（键盘用户看不见焦点）", 6,
                        len(interactive),
                        f"{filename} 可交互元素 ×{len(interactive)}，无 :focus 规则",
                        "加 :focus-visible 轮廓，别只做鼠标态"))

    # 22 有布局但无媒体查询
    layout = find_all(r"grid-template|display\s*:\s*(grid|flex)", css, re.I)
    if layout and not re.search(r"@media", css):
        hits.append(Hit("no-media-query", "有网格/弹性布局但无 @media 适配", 5,
                        len(layout), f"{filename} 布局声明 ×{len(layout)}，无 @media",
                        "至少加一档移动端断点，移动端流量通常占大头"))

    # 23 图片缺 alt
    imgs = find_all(r"<img\b[^>]*>", raw, re.I)
    no_alt = [m for m in imgs if not re.search(r"\balt\s*=", m.group(0), re.I)]
    add("img-no-alt", "img 缺 alt", 4, no_alt, raw,
        "补 alt 说明；纯装饰图写 alt=\"\"")

    # 24 内联样式汤
    inline = find_all(r"\bstyle\s*=\s*\"", raw, re.I)
    if len(inline) >= 10:
        hits.append(Hit("inline-style-soup", "内联 style 堆积", 4, len(inline),
                        f"{filename} style= ×{len(inline)}",
                        "抽到样式表，改版时才不用逐处找"))

    # 25 感叹号文案
    excl = find_all(r"[!！]", visible)
    if len(excl) >= 3:
        hits.append(Hit("exclamation-copy", "感叹号文案过多", 3, len(excl),
                        f"{filename} 可见文本感叹号 ×{len(excl)}",
                        "删感叹号，语气靠事实不靠标点"))

    return hits


RULE_COUNT = 25


def collect_files(paths):
    files = []
    for p in paths:
        path = Path(p)
        if path.is_dir():
            files += sorted(f for f in path.rglob("*")
                            if f.suffix.lower() in (".html", ".htm", ".css"))
        elif path.is_file():
            files.append(path)
        else:
            print(f"跳过不存在的路径: {p}", file=sys.stderr)
    return files


def grade(score):
    if score < 10:
        return "干净"
    if score < 25:
        return "轻微 AI 味"
    if score < 45:
        return "明显 AI 味"
    return "重度 AI 味（模板脸）"


def main(argv=None):
    ap = argparse.ArgumentParser(description="AI 味确定性检测（HTML/CSS）")
    ap.add_argument("paths", nargs="+", help="HTML/CSS 文件或目录")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--fail-above", type=float, default=None,
                    help="分数超过该值时退出码为 1（做门禁用）")
    args = ap.parse_args(argv)

    files = collect_files(args.paths)
    if not files:
        print("没有可扫描的 HTML/CSS 文件", file=sys.stderr)
        return 2

    all_hits = []
    per_file = {}
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace")
        hits = check_text(text, str(f))
        per_file[str(f)] = hits
        all_hits.extend(hits)

    raw_score = sum(h.points for h in all_hits)
    score = min(100.0, round(raw_score, 1))

    if args.json:
        print(json.dumps({
            "score": score, "grade": grade(score), "rules_checked": RULE_COUNT,
            "files": {k: [h.as_dict() for h in v] for k, v in per_file.items()},
        }, ensure_ascii=False, indent=2))
    else:
        print(f"AI 味分数: {score}/100（{grade(score)}）"
              f"｜扫描 {len(files)} 个文件，{RULE_COUNT} 条规则，命中 {len(all_hits)} 条")
        for fname, hits in per_file.items():
            if not hits:
                print(f"\n{fname}: 无命中")
                continue
            print(f"\n{fname}:")
            for h in sorted(hits, key=lambda x: -x.points):
                print(f"  [{h.points:>4}分] {h.name} ×{h.count}")
                print(f"         证据: {h.evidence}")
                print(f"         改法: {h.fix}")

    if args.fail_above is not None and score > args.fail_above:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
