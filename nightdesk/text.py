"""What the reader is expected to read, how long it is, and what it is allowed to link to."""
import json
import re

CARD_REF = re.compile(r"\[(c\d+)\]")
MAX_CARDS = 20
FIG_KINDS = {"柱": "bar", "线": "line", "占比": "share", "步骤": "steps"}
FIG_NAMES = {v: k for k, v in FIG_KINDS.items()}
MAX_FIGS = 2
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
LINK = re.compile(r"!?\[([^\]]*)\]\(\s*<?([^)\s>]*)>?[^)]*\)|https?://[^\s<>\"'）」】]+")


def main_part(md):
    """Everything before the appendix: the part the reader gets one minute for."""
    m = re.search(r"^##\s*附录", md, re.M)
    return md[:m.start()] if m else md


def visible_len(md):
    """Characters a reader actually sees before the appendix; link targets, card numbers and markup don't count."""
    text = re.sub(r"^##\s*图表\s*\n.*?(?=^##\s|\Z)", "", main_part(md), flags=re.M | re.S)  # a figure is looked at, not read
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = CARD_REF.sub("", text)
    text = re.sub(r"https?://\S+|^#+\s*|[*`>|\-]|\s", "", text, flags=re.M)
    return len(text)


def section(md, name):
    m = re.search(rf"^##\s*{name}\s*\n(.*?)(?=^##\s|\Z)", md, re.M | re.S)
    return m.group(1) if m else ""


def answer_of(md):
    """The answer section as one line of plain text, for cards and briefs."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", section(md, "答案"))
    return re.sub(r"\s+", " ", CARD_REF.sub("", text)).strip()[:400]


def points_of(md):
    """The bullets under 要点, in order. These are the claims a deliverable is held to."""
    return [m.group(1).strip() for m in re.finditer(r"^\s*(?:[-*+]|\d+[.、)])\s+(.+)$", section(md, "要点"), re.M)]


def parse_json(text):
    """The JSON object in a model reply, whatever chatter surrounds it. Raises ValueError when there is none."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in reply")
    value = json.loads(m.group(0))
    if not isinstance(value, dict):
        raise ValueError("reply is not a JSON object")
    return value


def parse_cards(text, start=0):
    """Evidence cards from a scout's reply, numbered from start + 1, and the things it could not find.

    The reply is labelled lines rather than JSON: a verbatim quote can hold any character, and a reply
    that fails to parse would mean paying for the whole search again.
    """
    cards, missing, cur = [], [], None
    for line in text.splitlines():
        m = re.match(r"\s*(?:[-*]\s*)?\**(论断|网址|日期|原文|没查到)\**\s*[：:]\s*(.*)", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        if key == "没查到":
            if val:
                missing.append(val[:200])
        elif key == "论断":
            cur = {"claim": val[:300], "url": "", "date": "", "quote": ""}
            cards.append(cur)
        elif cur is not None:
            if key == "网址":
                cur["url"] = val.strip("<>")
            elif key == "日期":
                cur["date"] = val[:20]
            else:
                cur["quote"] = re.sub(r'^[「“"](.*)[」”"]$', r"\1", val)[:300]
    good = [c for c in cards if c["claim"] and c["quote"] and re.fullmatch(r"https?://[^\s<>\"']+", c["url"])][:MAX_CARDS]
    for i, c in enumerate(good, start + 1):
        c["id"] = f"c{i}"
        c["url"] = c["url"].replace("(", "%28").replace(")", "%29")  # the address ends up inside a Markdown link
    return good, missing[:6]


def numbers(text):
    """Every number written out in a piece of text, thousands separators removed."""
    found = set()
    for m in NUMBER.findall(text):
        try:
            found.add(float(m.replace(",", "")))
        except ValueError:
            pass
    return found


def figures(md, cards, kind):
    """The figures a draft asks for under 图表 that can be drawn, and a reason for each thing that cannot.

    A chart is the most convincing thing on the page, so its numbers get the strictest rule in the pipeline:
    a number taken from the web has to appear, as written, in a card the checker confirmed. This is string
    matching, not judgement, and it is why the writer is told to copy numbers rather than convert them.
    """
    by_id = {c["id"]: c for c in cards}
    figs, dropped, cur = [], [], None
    for line in section(md, "图表").splitlines():
        m = re.match(r"\s*\**(图|类型|单位)\**\s*[：:]\s*(.*)", line)
        if m:
            key, val = m.group(1), m.group(2).strip().strip("*").strip()
            if key == "图":
                cur = {"title": val[:40], "type": "", "unit": "", "raw": []}
                figs.append(cur)
            elif cur is not None and key == "类型":
                cur["type"] = FIG_KINDS.get(val.strip("「」"), "")
            elif cur is not None:
                cur["unit"] = val[:20]
            continue
        m = re.match(r"\s*(?:[-*+]|\d+[.、)])\s+(.+)$", line)
        if m and cur is not None:
            cur["raw"].append([c.strip() for c in re.split(r"[|｜]", m.group(1))])
    kept = []
    for fig in figs:
        name, rows = fig["title"] or "没有标题的图", []
        if not fig["title"] or not fig["type"]:
            dropped.append(f"图「{name}」缺标题或类型，类型只能是 {'、'.join(FIG_KINDS)}")
            continue
        for cells in fig.pop("raw"):
            label = cells[0][:40]
            if not label:
                continue
            if fig["type"] == "steps":
                rows.append({"label": label, "note": " ".join(cells[1:])[:80]})
                continue
            value, src = cells[1] if len(cells) > 1 else "", " ".join(cells[2:])
            m = re.fullmatch(r"(-?)\s*[$¥€£]?\s*(" + NUMBER.pattern + r")\s*%?", value)
            if not m:
                dropped.append(f"图「{name}」的「{label}」：数值「{value}」不是一个数字")
                continue
            refs, n = CARD_REF.findall(src), float(m.group(2).replace(",", ""))
            if kind == "research" and not refs:
                dropped.append(f"图「{name}」的「{label}」：没标证据卡号")
                continue
            bad = [r for r in refs if r not in by_id]
            if bad:
                dropped.append(f"图「{name}」的「{label}」：{'、'.join(bad)} 不是核对通过的证据卡")
                continue
            if refs and not any(n in numbers(by_id[r]["claim"] + " " + by_id[r]["quote"]) for r in refs):
                dropped.append(f"图「{name}」的「{label}」：{m.group(2)} 这个数没有出现在 {'、'.join(refs)} 里")
                continue
            rows.append({"label": label, "value": m.group(1) + m.group(2), "src": CARD_REF.sub("", src).strip()[:80], "refs": refs})
        rows = rows[:6 if fig["type"] == "steps" else 8]
        if len(rows) < 2:
            dropped.append(f"图「{name}」能画的不到两行，整张不画")
            continue
        if len(kept) < MAX_FIGS:
            kept.append({**fig, "rows": rows})
    return kept, dropped


def redraw(md, figs):
    """Replace what the writer put under 图表 with the figures that passed, as tables any Markdown viewer shows."""
    def cell(text):
        return str(text).replace("|", "／").replace("\n", " ")

    out = []
    for f in figs:
        out.append(f"**{cell(f['title'])}**〔{FIG_NAMES[f['type']]}" + (f"｜{cell(f['unit'])}" if f["unit"] else "") + "〕\n")
        if f["type"] == "steps":
            out += ["| 步 | 做什么 | 说明 |", "| --- | --- | --- |"]
            out += [f"| {i} | {cell(r['label'])} | {cell(r['note'])} |" for i, r in enumerate(f["rows"], 1)]
        else:
            out += ["| 项 | 数值 | 出处 |", "| --- | --- | --- |"]
            out += [f"| {cell(r['label'])} | {r['value']} | {' '.join(f'[{x}]' for x in r['refs'])}{' ' if r['refs'] and r['src'] else ''}{cell(r['src'])} |"
                    for r in f["rows"]]
        out.append("")
    body = "## 图表\n\n" + "\n".join(out) + "\n" if figs else ""
    return re.sub(r"^##\s*图表\s*\n.*?(?=^##\s|\Z)", lambda m: body, md, count=1, flags=re.M | re.S)


def host(url):
    return re.sub(r"^https?://(?:www\.)?([^/:?#]+).*", r"\1", url)


def seal(md, cards):
    """Make a deliverable safe and checkable before it is written to disk.

    Links survive only if they point at a card's address: a writer that has read private files must not be
    able to smuggle them out inside a link someone will click. Card numbers become links to their source,
    and the cards that were cited are listed at the end with the sentence each one rests on.
    """
    by_id = {c["id"]: c for c in cards if c.get("verdict") == "supported"}
    allowed = {c["url"] for c in by_id.values()}

    def link(m):
        if m.group(2) is not None:
            return m.group(0) if m.group(2) in allowed else m.group(1)
        url = m.group(0).rstrip(".,;:!?，。；：、")
        return m.group(0) if url in allowed else "（链接已移除）"

    md = LINK.sub(link, md)
    used = []

    def ref(m):
        card = by_id.get(m.group(1))
        if not card:
            return ""
        if card not in used:
            used.append(card)
        return f"[{card['id']}]({card['url']})"

    md = CARD_REF.sub(ref, md).rstrip()
    if used:
        md += "\n\n## 证据卡\n" + "\n".join(
            f"- {c['id']} {c['claim']} 原文：「{c['quote']}」[{host(c['url'])}]({c['url']})" + (f" {c['date']}" if c["date"] else "")
            for c in sorted(used, key=lambda c: int(c["id"][1:])))
    return md + "\n"
