"""OneBot V11 网关实现。"""

from __future__ import annotations

import asyncio
import html

import nonebot
from nonebot.adapters.onebot.v11 import Bot

from rehearsal.models import Member, Message, split_message
from rehearsal.onebot import to_onebot


class OneBotGateway:
    """按需获取当前已登录的机器人账号。"""

    def __init__(
        self, *, max_message_chars: int = 1500, send_interval: float = 1.0
    ) -> None:
        self.max_message_chars = max(500, int(max_message_chars))
        self.send_interval = max(0.0, float(send_interval))
        self._bound: Bot | None = None

    def bind(self, bot: Bot) -> None:
        self._bound = bot

    def _bot(self) -> Bot:
        if self._bound is not None:
            return self._bound
        bots = nonebot.get_bots()
        if not bots:
            raise RuntimeError("没有已连接的 QQ 账号，请检查 NapCat 是否已登录")
        return next(iter(bots.values()))

    @property
    def self_id(self) -> str:
        try:
            return str(self._bot().self_id)
        except RuntimeError:
            return ""

    async def send_group(self, group_id: str, message: Message) -> str | None:
        bot = self._bot()
        message_ids: list[str] = []
        for index, chunk in enumerate(split_message(message, self.max_message_chars)):
            if index and self.send_interval:
                await asyncio.sleep(self.send_interval)
            result = await bot.send_group_msg(group_id=int(group_id), message=to_onebot(chunk))
            if isinstance(result, dict) and result.get("message_id") is not None:
                message_ids.append(str(result["message_id"]))
        return message_ids[-1] if message_ids else None

    async def send_private(self, qq: str, message: Message) -> str | None:
        bot = self._bot()
        message_ids: list[str] = []
        for index, chunk in enumerate(split_message(message, self.max_message_chars)):
            if index and self.send_interval:
                await asyncio.sleep(self.send_interval)
            result = await bot.send_private_msg(user_id=int(qq), message=to_onebot(chunk))
            if isinstance(result, dict) and result.get("message_id") is not None:
                message_ids.append(str(result["message_id"]))
        return message_ids[-1] if message_ids else None

    async def get_group_member_list(self, group_id: str) -> list[Member]:
        bot = self._bot()
        data = await bot.get_group_member_list(group_id=int(group_id))
        members: list[Member] = []
        for item in data or []:
            members.append(
                Member(
                    qq=str(item.get("user_id", "")),
                    nickname=str(item.get("nickname", "")),
                    card=str(item.get("card", "") or ""),
                    role=str(item.get("role", "member")),
                )
            )
        return members

    async def get_group_member_info(self, group_id: str, qq: str) -> Member | None:
        bot = self._bot()
        try:
            data = await bot.get_group_member_info(
                group_id=int(group_id), user_id=int(qq), no_cache=False
            )
        except Exception:
            return None
        if not data:
            return None
        return Member(
            qq=str(data.get("user_id", qq)),
            nickname=str(data.get("nickname", "")),
            card=str(data.get("card", "") or ""),
            role=str(data.get("role", "member")),
        )

    async def bot_is_group_admin(self, group_id: str) -> bool:
        bot = self._bot()
        info = await self.get_group_member_info(str(group_id), str(bot.self_id))
        return bool(info and info.role in ("owner", "admin"))

    async def get_group_notice(self, group_id: str) -> str | None:
        bot = self._bot()
        data = None
        last_error: Exception | None = None
        for action in ("_get_group_notice", "get_group_notice"):
            try:
                data = await bot.call_api(action, group_id=int(group_id))
                break
            except Exception as exc:  # 不同 OneBot / NapCat 版本接口名不同
                last_error = exc
        if data is None:
            if last_error is not None:
                raise RuntimeError(f"读取群公告失败：{last_error}") from last_error
            return None
        notices = data if isinstance(data, list) else []
        if isinstance(data, dict):
            notices = data.get("notices") or data.get("data") or []
        ordered = sorted(
            (item for item in notices if isinstance(item, dict)),
            key=lambda item: item.get("publish_time", 0),
            reverse=True,
        )
        for item in ordered:
            if item.get("send_to_new_member"):
                continue
            message = item.get("message")
            if isinstance(message, dict):
                text = str(message.get("text") or "")
            else:
                text = str(message or "")
            # NapCat 群公告文本里的换行 / 空格是 HTML 实体（&#10; / &nbsp;）
            text = html.unescape(text).replace("\xa0", " ")
            if text.strip():
                return text
        return None
