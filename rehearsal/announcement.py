"""群公告解析。

把 QQ 群公告文本拆成若干条排练草稿信息。解析器不访问数据库、不解析 QQ 成员，
只负责识别时间、人员文本、内容、备注和无法排期的说明；人员到群成员 / 演员表
的匹配由服务层完成。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime

from .fields import MENTION_TOKEN_RE
from .timeparse import TimeParseError, parse_time


@dataclass(slots=True)
class AnnouncementEvent:
    """公告中识别出的一条排练。"""

    header: str
    start_at: datetime
    end_at: datetime
    open_end: bool
    time_notes: list[str] = field(default_factory=list)
    participants: list[str] = field(default_factory=list)
    location: str = ""
    content: list[str] = field(default_factory=list)
    remark: str = ""


@dataclass(slots=True)
class AnnouncementParseResult:
    title: str = ""
    events: list[AnnouncementEvent] = field(default_factory=list)
    global_notes: list[str] = field(default_factory=list)
    untimed: list[str] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


_TITLE_RE = re.compile(r"^[【\[]\s*(.+?)\s*[】\]]$")
_PERIODS = "凌晨|清晨|早上|早晨|上午|中午|下午|傍晚|晚上|晚间|夜里|夜晚|晚|早"
_PERIOD_WORD_RE = re.compile(_PERIODS)
_CN_NUM = r"[零一二两三四五六七八九十]{1,3}"
_HOUR = rf"(?:\d{{1,2}}|{_CN_NUM})"
_CLOCK = r"(?::\d{2}|[点时時](?:半|\d{1,2}\s*分?|钟)?)"
_DATE_STRIP_RE = re.compile(
    r"(?:(?P<mod>下下|下|本|这)?\s*(?:周|星期|礼拜)\s*(?P<wd>[一二三四五六日天1-7])"
    r"|(?<!\d)\d{4}\s*[年/.\-]\s*\d{1,2}\s*[月/.\-]\s*\d{1,2}\s*日?"
    r"|(?<!\d)\d{1,2}\s*[月/.]\s*\d{1,2}\s*日?(?!\d)"
    r"|大后天|后天|明天|明日|今天|今日)"
)
_DATE_HINT_RE = re.compile(_DATE_STRIP_RE.pattern)
_TIME_STRIP_RE = re.compile(
    rf"(?:(?:{_PERIODS})?\s*{_HOUR}\s*(?:{_CLOCK})?\s*[-~～—–至到]\s*"
    rf"(?:{_PERIODS})?\s*{_HOUR}\s*(?:{_CLOCK})?"
    rf"|(?:{_PERIODS})?\s*{_HOUR}\s*(?:{_CLOCK}|起))"
)
_TIME_HINT_RE = re.compile(
    rf"(?:\d{{1,2}}\s*[:：]\s*\d{{2}}|\d{{1,2}}\s*[点时時]|{_CN_NUM}\s*[点时時]"
    rf"|\d{{1,2}}\s*[~～\-—–至到]\s*\d{{1,2}})"
)
_FIELD_RE = re.compile(
    r"^\s*(?P<key>人员|参与人员|参加人员|参加人|内容|排练内容|地点|地址|场地|备注|说明)"
    r"\s*[:：;；=]\s*(?P<value>.*)$"
)
_FIELD_KEYS = {
    "人员": "participants",
    "参与人员": "participants",
    "参加人员": "participants",
    "参加人": "participants",
    "内容": "content",
    "排练内容": "content",
    "地点": "location",
    "地址": "location",
    "场地": "location",
    "备注": "remark",
    "说明": "remark",
}
_COMMON_TAGS = {"湖", "湖区", "牌", "牌区"}
_TAG_RE = re.compile(r"[\u4e00-\u9fff]{1,3}区$")


def _is_nickname_suffix(token: str, known_tags: set[str]) -> bool:
    """``湖`` / ``湖区`` 等作为昵称的一部分出现（如 ``@张三 湖区``）。"""
    return bool(token) and (
        token in known_tags or token in _COMMON_TAGS or bool(_TAG_RE.match(token))
    )


def _parse_participant_entries(text: str, known_tags: set[str]) -> list[str]:
    """把一行人员拆成完整条目，保留昵称中的空格（如 ``@张三 湖区``）。"""
    if not text or not text.strip():
        return []
    placeholders: dict[str, str] = {}
    work = text
    for index, match in enumerate(MENTION_TOKEN_RE.finditer(text)):
        placeholder = f"\x04{index}\x04"
        placeholders[placeholder] = match.group(0)
        work = work.replace(match.group(0), placeholder, 1)

    tokens = [part for part in re.split(r"[\s,，、;；]+", work.strip()) if part]
    result: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in placeholders:
            # 真实 QQ @ 段后面可能紧跟昵称后缀，消费掉避免变成文本人员。
            if index + 1 < len(tokens) and _is_nickname_suffix(tokens[index + 1], known_tags):
                index += 1
            result.append(token)
        elif token.startswith("@"):
            name = token[1:]
            if not name:
                index += 1
                continue
            if index + 1 < len(tokens) and _is_nickname_suffix(tokens[index + 1], known_tags):
                name = f"{name} {tokens[index + 1]}"
                index += 1
            result.append(f"@{name}")
        elif _is_nickname_suffix(token, known_tags):
            # 孤立的昵称后缀不单独作为人员。
            pass
        else:
            result.append(token)
        index += 1

    for placeholder, original in placeholders.items():
        result = [item.replace(placeholder, original) for item in result]
    return result


def _split_inline_mentions(
    text: str, known_tags: set[str]
) -> tuple[list[str], str]:
    """从事件标题行拆出 @ 人员（含昵称后缀）与剩余内容。"""
    remaining = text
    mentions: list[str] = []
    placeholders: dict[str, str] = {}
    for index, match in enumerate(MENTION_TOKEN_RE.finditer(remaining)):
        placeholder = f"\x04{index}\x04"
        placeholders[placeholder] = match.group(0)
        remaining = remaining.replace(match.group(0), placeholder, 1)

    content_tokens: list[str] = []
    tokens = [part for part in re.split(r"[\s,，、;；]+", remaining.strip()) if part]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in placeholders:
            if index + 1 < len(tokens) and _is_nickname_suffix(tokens[index + 1], known_tags):
                index += 1
            mentions.append(placeholders[token])
        elif token.startswith("@"):
            name = token[1:]
            if not name:
                index += 1
                continue
            if index + 1 < len(tokens) and _is_nickname_suffix(tokens[index + 1], known_tags):
                name = f"{name} {tokens[index + 1]}"
                index += 1
            mentions.append(f"@{name}")
        elif _is_nickname_suffix(token, known_tags) and mentions:
            # 昵称后缀已在上面和 @ 合并，孤立的忽略。
            pass
        else:
            content_tokens.append(token)
        index += 1

    content = " ".join(content_tokens)
    for placeholder, original in placeholders.items():
        content = content.replace(placeholder, original)
    return mentions, content.strip()


def _strip_time_and_date(line: str) -> str:
    text = _DATE_STRIP_RE.sub(" ", line, count=1)
    text = _TIME_STRIP_RE.sub(" ", text, count=1)
    return re.sub(r"\s+", " ", text).strip(" ，,。;；、")


def _is_untimed_activity(line: str) -> bool:
    return bool(
        _DATE_HINT_RE.search(line)
        and _PERIOD_WORD_RE.search(line)
        and not _TIME_HINT_RE.search(line)
    )


def parse_announcement(
    text: str,
    *,
    now: datetime,
    evening_threshold: int = 9,
    known_tags: set[str] | None = None,
) -> AnnouncementParseResult:
    """解析群公告文本。"""
    if now.tzinfo is None:
        raise ValueError("now 必须带时区")
    text = html.unescape(text or "").replace("\xa0", " ")
    tags = {tag.strip() for tag in (known_tags or set()) if tag and tag.strip()}
    result = AnnouncementParseResult()
    lines = [line.strip() for line in (text or "").splitlines()]
    title_seen = False

    current: AnnouncementEvent | None = None
    current_remark_lines: list[str] = []
    current_content_from_field = False

    def finalize() -> None:
        nonlocal current, current_remark_lines, current_content_from_field
        if current is None:
            return
        if current_remark_lines:
            current.remark = "\n".join(current_remark_lines)
        if not current.participants:
            result.issues.append(f"排练「{current.header}」缺少参与人员")
        result.events.append(current)
        current = None
        current_remark_lines = []
        current_content_from_field = False

    index = 0
    while index < len(lines):
        line = lines[index]
        if not line:
            finalize()
            index += 1
            continue

        if not title_seen and not result.events and current is None:
            title_match = _TITLE_RE.match(line)
            if title_match:
                result.title = title_match.group(1).strip()
                title_seen = True
                index += 1
                continue

        # 兼容“周六”单独一行、下一行写时间的情况。
        combined = line
        consumed_next = False
        if (
            _DATE_HINT_RE.search(line)
            and not _TIME_HINT_RE.search(line)
            and index + 1 < len(lines)
            and _TIME_HINT_RE.search(lines[index + 1])
            and not _DATE_HINT_RE.search(lines[index + 1])
        ):
            combined = f"{line} {lines[index + 1]}"
            consumed_next = True

        is_event = bool(
            _DATE_HINT_RE.search(combined) and _TIME_HINT_RE.search(combined)
        )
        if is_event:
            finalize()
            try:
                parsed = parse_time(combined, now=now, evening_threshold=evening_threshold)
            except TimeParseError as exc:
                result.issues.append(f"无法解析时间：{combined}（{exc}）")
                index += 2 if consumed_next else 1
                continue
            stripped = _strip_time_and_date(combined)
            participants, inline_content = _split_inline_mentions(stripped, tags)
            current = AnnouncementEvent(
                header=combined,
                start_at=parsed.start,
                end_at=parsed.end,
                open_end=parsed.open_end,
                time_notes=list(parsed.notes),
                participants=participants,
                content=[inline_content] if inline_content else [],
            )
            current_content_from_field = False
            index += 2 if consumed_next else 1
            continue

        field_match = _FIELD_RE.match(line)
        if field_match and current is not None:
            key = _FIELD_KEYS[field_match.group("key")]
            value = field_match.group("value").strip()
            if key == "participants":
                current.participants.extend(_parse_participant_entries(value, tags))
            elif key == "content":
                current.content = [value] if value else []
                current_content_from_field = True
            elif key == "location":
                current.location = value
            elif key == "remark":
                if value:
                    current_remark_lines.append(value)
            index += 1
            continue

        if current is not None and line.startswith(("@", "\x01")):
            current.participants.extend(_parse_participant_entries(line, tags))
            index += 1
            continue

        if current is not None:
            # 事件块中的自由文本视为该条排练的备注；若前面内容字段为空且
            # 还没有内容，也保留为备注，不擅自猜测成内容。
            current_remark_lines.append(line)
            index += 1
            continue

        if _is_untimed_activity(line):
            result.untimed.append(line)
        else:
            result.global_notes.append(line)
        index += 1

    finalize()

    # 若存在“只有时间提示没有日期”的含时间行，提示而不是静默忽略。
    for line in result.global_notes + result.untimed:
        if _TIME_HINT_RE.search(line) and not _DATE_HINT_RE.search(line):
            result.issues.append(f"无法确定日期：{line}")
    return result
