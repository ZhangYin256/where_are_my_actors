"""群公告解析与自动发布测试。"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from rehearsal.announcement import parse_announcement
from rehearsal.models import Member
from rehearsal.timeparse import format_preview_time

TZ = ZoneInfo("Asia/Shanghai")
NOW = datetime(2026, 12, 15, 21, 0, tzinfo=TZ)  # 周二晚上

SAMPLE = """【第十三周排练活动】
周六下午 1~6
人员：全体演员
内容；基础训练
来不了的人请提前私信我请假

周四晚上七点过唱段
@李四 湖 @王五 湖

周五晚上七点过唱段
@赵六 湖 @钱七 @孙八

周六@张三 湖区 12点钟提前来老师指导一下台词

周天早上9点过唱段
@张三 湖区 @周九 湖

打算按这个这周把唱段比较碎的人唱段都过一遍，周六主要把牌区的人唱段完整过一过然后大家合，再排调度，其他人下周过。

@全体成员 没问题的话回复一下噢~
没艾特到的人想过来一起练歌也欢迎噢~

注意⚠️：记得带剧本
本周周二，周三，周五，周六早上可以来一排背台词/歌词/学发音/背自己的专业书也行xx，自愿参与不强制"""

EXTRA_MEMBERS = [
    Member("20001", "李四", card="李四 湖"),
    Member("20002", "王五", card="王五 湖"),
    Member("20003", "赵六", card="赵六 湖"),
    Member("20004", "钱七", card="钱七"),
    Member("20005", "孙八", card="孙八"),
    Member("20006", "张三", card="张三 湖区"),
    Member("20007", "周九", card="周九 湖"),
]


def test_parse_sample_announcement():
    result = parse_announcement(
        SAMPLE, now=NOW, known_tags={"湖", "湖区"}
    )
    assert result.title == "第十三周排练活动"
    assert result.issues == []
    assert len(result.events) == 5

    first, second, third, fourth, fifth = result.events

    assert format_preview_time(first.start_at, first.end_at, first.open_end) == (
        "2026-12-19 周六 13:00-18:00"
    )
    assert first.open_end is False
    assert first.participants == ["全体演员"]
    assert first.content == ["基础训练"]
    assert first.remark == "来不了的人请提前私信我请假"

    assert format_preview_time(second.start_at, second.end_at, second.open_end) == (
        "2026-12-17 周四 19:00 起"
    )
    assert second.open_end is True
    assert second.participants == ["@李四 湖", "@王五 湖"]
    assert second.content == ["过唱段"]

    assert format_preview_time(third.start_at, third.end_at, third.open_end) == (
        "2026-12-18 周五 19:00 起"
    )
    assert third.participants == ["@赵六 湖", "@钱七", "@孙八"]

    assert format_preview_time(fourth.start_at, fourth.end_at, fourth.open_end) == (
        "2026-12-19 周六 12:00 起"
    )
    assert fourth.participants == ["@张三 湖区"]
    assert fourth.content == ["提前来老师指导一下台词"]

    assert format_preview_time(fifth.start_at, fifth.end_at, fifth.open_end) == (
        "2026-12-20 周日 09:00 起"
    )
    assert fifth.participants == ["@张三 湖区", "@周九 湖"]

    assert any("自愿参与不强制" in line for line in result.untimed)
    assert any("记得带剧本" in line for line in result.global_notes)
    assert any("@全体成员" in line for line in result.global_notes)


def prepare_sample_group(app):
    app.clock.set(NOW)
    app.gateway.groups["100001"].extend(EXTRA_MEMBERS)
    app.gateway.group_notices["100001"] = SAMPLE


async def test_parse_announcement_direct_publish_summary_only(app):
    prepare_sample_group(app)
    reply = await app.text("#解析公告")
    assert "【公告解析】第十三周排练活动" in reply
    assert "12月19日 周六 13:00-18:00" in reply
    assert "12月17日 周四 19:00 起" in reply
    assert "12月19日 周六 12:00 起" in reply
    assert "12月20日 周日 09:00 起" in reply
    assert "已创建 5 条排练" in reply
    assert "未逐条发送排练通知" in reply
    assert "记得带剧本" in reply
    assert "自愿参与不强制" in reply
    assert "【公告解析预览】" not in reply
    assert "#确认公告" not in reply
    # 只回复汇总，不逐条发送正式通知
    assert app.gateway.messages_to("100001") == []

    rehearsals = app.repo.list_rehearsals(
        app.troupe_a.id, statuses=("published",)
    )
    rehearsals.sort(key=lambda item: item.seq)
    assert [item.seq for item in rehearsals] == [1, 2, 3, 4, 5]

    first = rehearsals[0]
    assert first.open_end is False
    assert first.participant_mode == "all"
    assert first.content == ["基础训练"]
    assert "来不了的人请提前私信我请假" in first.remark
    assert "记得带剧本" in first.remark
    assert "自愿参与不强制" in first.remark
    assert first.location == ""

    second = rehearsals[1]
    assert second.open_end is True
    assert [p.display_name for p in second.participants] == ["李四 湖", "王五 湖"]
    assert all(p.precise for p in second.participants)
    assert all(p.remark_tag == "" for p in second.participants)
    assert [p.qq_id for p in second.participants] == ["20001", "20002"]
    assert second.content == ["过唱段"]
    assert "记得带剧本" in second.remark
    assert "来不了的人" not in second.remark

    fourth = rehearsals[3]
    assert fourth.open_end is True
    assert [p.display_name for p in fourth.participants] == ["张三 湖区"]
    assert fourth.participants[0].precise is True
    assert fourth.participants[0].qq_id == "20006"
    assert fourth.participants[0].remark_tag == ""
    assert fourth.content == ["提前来老师指导一下台词"]

    for rehearsal in rehearsals:
        assert rehearsal.status == "published"
        assert rehearsal.remind_minutes == (30,)
        assert len(app.repo.pending_jobs(rehearsal.id)) == 1


async def test_parse_announcement_skips_duplicates(app):
    prepare_sample_group(app)
    first = await app.text("#解析公告")
    assert "已创建 5 条排练" in first

    second = await app.text("#解析公告")
    assert "未创建新的排练" in second
    assert "已存在相同排练，已跳过" in second
    assert len(app.repo.list_rehearsals(app.troupe_a.id, statuses=("published",))) == 5
    assert app.gateway.messages_to("100001") == []


async def test_parse_announcement_from_pasted_text(app):
    app.clock.set(NOW)
    app.gateway.groups["100001"].extend(EXTRA_MEMBERS)
    text = (
        "#解析公告\n"
        "周一晚上七点过唱段\n"
        "@李四 湖 @王五 湖"
    )
    reply = await app.text(text)
    assert "已创建 1 条排练" in reply
    assert "19:00 起" in reply
    rehearsal = app.repo.get_rehearsal(app.troupe_a.id, 1)
    assert rehearsal is not None
    assert rehearsal.open_end is True
    assert {p.display_name for p in rehearsal.participants} == {"李四 湖", "王五 湖"}


async def test_parse_announcement_with_unresolved_person_requires_confirmation(app):
    app.clock.set(NOW)
    app.gateway.group_notices["100001"] = (
        "周五晚上七点过唱段\n@不存在的人 湖"
    )
    preview = await app.text("#解析公告")
    assert "【公告解析预览】A001" in preview
    assert "无法匹配到群成员" in preview
    assert "#确认公告 A001" in preview
    assert "#取消公告 A001" in preview
    assert app.repo.get_rehearsal(app.troupe_a.id, 1) is None

    confirmed = await app.text("#确认公告 A001")
    assert "已创建 1 条排练" in confirmed
    rehearsal = app.repo.get_rehearsal(app.troupe_a.id, 1)
    assert rehearsal is not None
    assert rehearsal.participants[0].display_name == "不存在的人 湖"
    assert rehearsal.participants[0].precise is False
    assert app.gateway.messages_to("100001") == []


async def test_confirm_announcement_without_preview_id(app):
    app.clock.set(NOW)
    app.gateway.group_notices["100001"] = (
        "周五晚上七点过唱段\n@不存在的人 湖"
    )
    preview = await app.text("#解析公告")
    assert "如确认发布，请发送：\n#确认公告\n" in preview
    assert "取消：\n#取消公告\n" in preview
    confirmed = await app.text("#确认公告")
    assert "已创建 1 条排练" in confirmed
    assert app.repo.get_rehearsal(app.troupe_a.id, 1) is not None


async def test_parse_announcement_preview_cancel_and_partial(app):
    app.clock.set(NOW)
    app.gateway.group_notices["100001"] = (
        "周五晚上七点过唱段\n@不存在的人 湖\n\n"
        "周六晚上七点过唱段\n@不存在的人2 湖"
    )
    preview = await app.text("#解析公告")
    assert "确认公告 A001 1,3" in preview
    partial = await app.text("#确认公告 A001 2")
    assert "已创建 1 条排练" in partial
    assert "编号 1" in partial
    rehearsals = app.repo.list_rehearsals(app.troupe_a.id, statuses=("published",))
    assert len(rehearsals) == 1
    assert rehearsals[0].participants[0].display_name == "不存在的人2 湖"

    app.gateway.group_notices["100001"] = (
        "周日晚上七点过唱段\n@不存在的人3 湖"
    )
    preview2 = await app.text("#解析公告")
    assert "【公告解析预览】A002" in preview2
    cancelled = await app.text("#取消公告 A002")
    assert "已取消本次公告发布操作" in cancelled


async def test_parse_announcement_without_notice_shows_help(app):
    text = await app.text("#解析公告")
    assert "没有读取到群公告" in text
    assert "#解析公告 公告内容" in text


async def test_parse_announcement_requires_publish_permission(app):
    text = await app.text(
        "#解析公告 周五晚上七点过唱段\n@王五",
        qq="10003",
        role="member",
        nickname="王五",
    )
    assert "权限不足" in text


async def test_parse_announcement_without_participants_reports_error(app):
    app.clock.set(NOW)
    text = await app.text("#解析公告 周五晚上七点过唱段")
    assert "缺少参与人员" in text
    assert app.repo.get_rehearsal(app.troupe_a.id, 1) is None
