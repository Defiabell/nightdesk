"""What the reader is expected to read, and how long it is."""
import json
import re


def main_part(md):
    """Everything before the appendix: the part the reader gets one minute for."""
    m = re.search(r"^##\s*附录", md, re.M)
    return md[:m.start()] if m else md


def visible_len(md):
    """Characters a reader actually sees before the appendix; link targets and markup don't count."""
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", main_part(md))
    text = re.sub(r"https?://\S+|^#+\s*|[*`>|\-]|\s", "", text, flags=re.M)
    return len(text)


def answer_of(md):
    """The answer section as one line of plain text, for cards and briefs."""
    m = re.search(r"^##\s*答案\s*\n(.*?)(?=^##\s|\Z)", md, re.M | re.S)
    if not m:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", m.group(1))).strip()[:400]


def parse_json(text):
    """The JSON object in a model reply, whatever chatter surrounds it. Raises ValueError when there is none."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in reply")
    value = json.loads(m.group(0))
    if not isinstance(value, dict):
        raise ValueError("reply is not a JSON object")
    return value
