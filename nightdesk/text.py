"""What the reader is expected to read, how long it is, and what it is allowed to link to."""
import json
import re

CARD_REF = re.compile(r"\[(c\d+)\]")
MAX_CARDS = 20
LINK = re.compile(r"!?\[([^\]]*)\]\(\s*<?([^)\s>]*)>?[^)]*\)|https?://[^\s<>\"'）」】]+")


def main_part(md):
    """Everything before the appendix: the part the reader gets one minute for."""
    m = re.search(r"^##\s*附录", md, re.M)
    return md[:m.start()] if m else md


def visible_len(md):
    """Characters a reader actually sees before the appendix; link targets, card numbers and markup don't count."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", main_part(md))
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
