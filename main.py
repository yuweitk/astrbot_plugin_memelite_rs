import asyncio
import base64
import json
import os
import random
import re
import aiohttp
from urllib.parse import quote, unquote, urlparse
from meme_generator import (
    DeserializeError,
    ImageAssetMissing,
    ImageDecodeError,
    ImageEncodeError,
    ImageNumberMismatch,
    MemeFeedback,
    TextNumberMismatch,
    TextOverLength,
)
from meme_generator import Meme, get_memes
from meme_generator import Image as MemeImage
from meme_generator.resources import check_resources_in_background
from meme_generator.tools import MemeProperties, MemeSortBy, render_meme_list
from astrbot import logger
from astrbot.api.event import filter
from astrbot.api.star import Context, Star, register
from astrbot.core import AstrBotConfig
from astrbot.core.platform import AstrMessageEvent

import io
from typing import List, Union
import astrbot.core.message.components as Comp
from astrbot.core.star.filter.event_message_type import EventMessageType
from PIL import Image

# QQ 官方 Bot 头像回退模板
# {appid} 替换为QQ机器人AppID, {member_openid} 替换为用户openid
_AVATAR_TEMPLATE = "https://q.qlogo.cn/qqapp/{appid}/{member_openid}/0"


@register(
    "astrbot_plugin_memelite_rs",
    "Zhalslar",
    "表情包生成器，制作各种沙雕表情（Rust重构版，速度快占用小） ",
    "2.0.7",
    "https://github.com/yuweitk/astrbot_plugin_memelite_rs",
)
class MemePlugin(Star):
    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

        self.memes_disabled_list: list[str] = config.get("memes_disabled_list", [])
        self.sort_by_str: str = config.get("sort_by_str", "key")

        self.memes: list[Meme] = get_memes()
        self.meme_keywords = [
            keyword for meme in self.memes for keyword in meme.info.keywords
        ]

        self.prefix: str = config.get("prefix", "")

        self.fuzzy_match: int = config.get("fuzzy_match", True)
        self.is_compress_image: bool = config.get("is_compress_image", True)

        self.is_check_resources: bool = config.get("is_check_resources", True)
        if self.is_check_resources:
            logger.info("正在检查memes资源文件...")
            check_resources_in_background()

    @filter.command("meme帮助", alias={"表情帮助"})
    async def memes_help(self, event: AstrMessageEvent):
        "查看有哪些关键词可以触发meme"
        sort_by_map = {
        "key": MemeSortBy.Key,
        "keywords": MemeSortBy.Keywords,
        "keywords_pinyin": MemeSortBy.KeywordsPinyin,
        "date_created": MemeSortBy.DateCreated,
        "date_modified": MemeSortBy.DateModified
        }
        sort_by = sort_by_map.get(self.sort_by_str) or MemeSortBy.KeywordsPinyin

        meme_properties: dict[str, MemeProperties] = {}
        for meme in self.memes:
            properties = MemeProperties(disabled=False, hot=False, new=False)
            meme_properties[meme.key] = properties

        # 使用 asyncio.to_thread 来运行同步函数
        output: bytes | None = await asyncio.to_thread(
            render_meme_list,  # type: ignore
            meme_properties=meme_properties,
            exclude_memes=[],
            sort_by=sort_by,
            sort_reverse=False,
            text_template="{index}. {keywords}",
            add_category_icon=True,
        )
        if output:
            yield event.chain_result([Comp.Image.fromBytes(output)])
        else:
            yield event.plain_result("meme列表图生成失败")


    @filter.command("meme详情", alias={"表情详情"})
    async def meme_details_show(
        self, event: AstrMessageEvent, keyword: str | int | None = None
    ):
        "查看指定meme需要的参数"
        if not keyword:
            yield event.plain_result("未指定要查看的meme")
            return
        keyword = str(keyword)
        target_keyword = next((k for k in self.meme_keywords if k == keyword), None)
        if target_keyword is None:
            yield event.plain_result("未支持的meme关键词")
            return

        # 匹配meme
        meme = self._find_meme(keyword)
        if not meme:
            yield event.plain_result("未找到相关meme")
            return

        # 提取meme的所有参数
        name = meme.key
        info = meme.info
        params = info.params
        keywords = info.keywords
        min_images = params.min_images
        max_images = params.max_images
        min_texts = params.min_texts
        max_texts = params.max_texts
        default_texts = params.default_texts
        tags = info.tags

        meme_info = ""
        if name:
            meme_info += f"名称：{name}\n"

        if keywords:
            meme_info += f"别名：{keywords}\n"

        if max_images > 0:
            meme_info += (
                f"所需图片：{min_images}张\n"
                if min_images == max_images
                else f"所需图片：{min_images}~{max_images}张\n"
            )

        if max_texts > 0:
            meme_info += (
                f"所需文本：{min_texts}段\n"
                if min_texts == max_texts
                else f"所需文本：{min_texts}~{max_texts}段\n"
            )

        if default_texts:
            meme_info += f"默认文本：{default_texts}\n"

        if tags:
            meme_info += f"标签：{list(tags)}\n"

        preview: bytes = meme.generate_preview()  # type: ignore
        chain = [
            Comp.Plain(meme_info),
            Comp.Image.fromBytes(preview),
        ]
        yield event.chain_result(chain)

    @filter.command("禁用meme")
    async def add_supervisor(
        self, event: AstrMessageEvent, meme_name: str | None = None
    ):
        """禁用meme"""
        if not meme_name:
            yield event.plain_result("未指定要禁用的meme")
            return
        if meme_name not in self.meme_keywords:
            yield event.plain_result(f"meme: {meme_name} 不存在")
            return
        if meme_name in self.memes_disabled_list:
            yield event.plain_result(f"meme: {meme_name} 已被禁用")
            return
        self.memes_disabled_list.append(meme_name)
        self.config.save_config(replace_config=self.config)
        yield event.plain_result(f"已禁用meme: {meme_name}")
        logger.info(f"当前禁用meme: {self.config['memes_disabled_list']}")

    @filter.command("启用meme")
    async def remove_supervisor(
        self, event: AstrMessageEvent, meme_name: str | None = None
    ):
        """启用meme"""
        if not meme_name:
            yield event.plain_result("未指定要禁用的meme")
            return
        if meme_name not in self.meme_keywords:
            yield event.plain_result(f"meme: {meme_name} 不存在")
            return
        if meme_name not in self.memes_disabled_list:
            yield event.plain_result(f"meme: {meme_name} 未被禁用")
            return
        self.memes_disabled_list.remove(meme_name)
        self.config.save_config(replace_config=self.config)
        yield event.plain_result(f"已禁用meme: {meme_name}")

    @filter.command("meme黑名单")
    async def list_supervisors(self, event: AstrMessageEvent):
        """查看禁用的meme"""
        yield event.plain_result(f"当前禁用的meme: {self.memes_disabled_list}")

    async def _random_meme_logic(self, event: AstrMessageEvent, message_str: str):
        """随机meme内部逻辑。由 meme_handle 调用。"""
        try:
            # 提取触发词后面的文本
            triggers = ["随机meme", "随机表情", "来一张"]
            matched = next((t for t in triggers if message_str.startswith(t)), "随机meme")
            text = message_str.removeprefix(matched).strip() or None
            logger.info(f"[memelite_rs] 随机: 匹配={matched}, 文本={text}")

            # 排除被禁用的meme
            available = [m for m in self.memes if m.key not in self.memes_disabled_list]
            if not available:
                logger.warning("[memelite_rs] 随机: 没有可用meme")
                yield event.plain_result("没有可用的meme了……全被你禁光了是吧。")
                return

            # 先收集可用素材，再按素材能力筛选模因
            send_id = event.get_sender_id()
            self_id = event.get_self_id()
            sender_name = str(event.get_sender_name())

            meme_images: list[MemeImage] = []
            # 头像：发送者
            if avatar := await self.get_avatar(event, send_id):
                meme_images.append(MemeImage(sender_name, avatar))
            # 还不够 → bot头像
            if len(meme_images) < max(m.info.params.max_images for m in available):
                if bot_avatar := await self._get_bot_avatar(event):
                    meme_images.append(MemeImage("我", bot_avatar))

            # 文本
            texts: list[str] = []
            if text and text.strip():
                texts = text.strip().split()

            # 按素材能力筛选：min_images <= 拥有图片数, min_texts <= 拥有文字数
            image_count = len(meme_images)
            text_count = len(texts)

            # 如果用户提供了文字，优先选需要文字的模因
            if text_count > 0:
                candidates = [
                    m for m in available
                    if m.info.params.min_images <= image_count
                    and m.info.params.min_texts <= text_count
                    and m.info.params.max_texts > 0
                ]
                if not candidates:
                    candidates = [
                        m for m in available
                        if m.info.params.min_images <= image_count
                        and m.info.params.min_texts <= text_count
                    ]
            else:
                candidates = [
                    m for m in available
                    if m.info.params.min_images <= image_count
                    and m.info.params.min_texts <= text_count
                ]

            if not candidates:
                # 退而求其次：只要求图片数量匹配
                candidates = [
                    m for m in available
                    if m.info.params.min_images <= image_count
                ]
            if not candidates:
                # 再退：完全不筛选
                candidates = available

            meme = random.choice(candidates)
            params = meme.info.params

            # 裁剪到模因允许的上限
            use_images = meme_images[: params.max_images]
            use_texts = texts[: params.max_texts]
            # 文本还不够 → 用默认文本填充
            if len(use_texts) < params.min_texts and params.default_texts:
                use_texts.extend(params.default_texts)
            use_texts = use_texts[: params.max_texts]

            # 获取发送者额外信息（昵称/性别）
            options: dict[str, Union[bool, str, int, float]] = {}
            if result := await self._get_extra(event, target_id=send_id):
                nickname, sex = result
                options["name"], options["gender"] = nickname, sex

            # 生成
            logger.info(f"[memelite_rs] 随机: selected={meme.key} images={len(use_images)} texts={use_texts} candidates={len(candidates)}")
            image = await self._meme_generate(meme, use_images, use_texts, options)
            if not image:
                yield event.plain_result("meme生成失败……再试一次？")
                return

            if self.is_compress_image:
                try:
                    image = self.compress_image(image) or image
                except Exception:
                    pass

            chain = [
                Comp.Plain(f"\U0001f3b2 抽到了「{meme.key}」"),
                Comp.Image.fromBytes(image),
            ]
            yield event.chain_result(chain)
        except Exception as e:
            logger.error(f"[memelite_rs] 随机异常: {e}", exc_info=True)
            yield event.plain_result(f"随机meme出错了……{type(e).__name__}")

    @filter.event_message_type(EventMessageType.ALL, priority=100000)
    async def meme_handle(self, event: AstrMessageEvent):
        """
        处理 meme 生成的主流程。

        功能描述：
        - 支持匹配所有 meme 关键词。
        - 支持从原始消息中提取参数, 空格隔开参数。
        - 支持引用消息传参 。
        - 自动获取消息发送者、被 @ 的用户以及 bot 自身的相关参数。
        """

        # 前缀模式
        if self.prefix:
            chain = event.get_messages()
            if not chain:
                return
            first_seg = chain[0]
            # 前缀触发
            if isinstance(first_seg, Comp.Plain):
                if not first_seg.text.startswith(self.prefix):
                    return
            if isinstance(first_seg, Comp.Reply) and len(chain) > 1:
                second_seg = chain[1]
                if isinstance(
                    second_seg, Comp.Plain
                ) and not second_seg.text.startswith(self.prefix):
                    return
            # @bot触发
            elif isinstance(first_seg, Comp.At):
                if str(first_seg.qq) != str(event.get_self_id()):
                    return
            else:
                return

        message_str = event.get_message_str().removeprefix(self.prefix)
        if not message_str:
            return

        # ---- 入口日志（调试用，稳定后可删除） ----
        logger.info(f"[memelite_rs] handle: {message_str[:40]}")

        # 剥掉 <@openid> 方便关键词匹配（QQ官方Bot的@在纯文本里）
        match_str = re.sub(r"<@[A-Z0-9]+>", "", message_str).strip()

        # ---- 随机 meme ----
        random_triggers = ["随机meme", "随机表情", "来一张"]
        if any(match_str.startswith(t) for t in random_triggers):
            logger.info(f"[memelite_rs] 随机meme触发: {match_str[:30]}")
            async for result in self._random_meme_logic(event, message_str):
                yield result
            return

        # 空消息保护：纯 @ / 纯空白剥掉 <@openid> 后 match_str 会变成空串，
        # 此时 match_str.split()[0] 会抛 IndexError，必须提前返回
        if not match_str:
            logger.info(f"[memelite_rs] 剥除@后为空，跳过: '{message_str[:40]}'")
            return

        if self.fuzzy_match:
            # 模糊匹配：检查关键词是否在消息字符串中
            keyword = next((k for k in self.meme_keywords if k in match_str), None)
        else:
            # 精确匹配：检查关键词是否等于消息字符串的第一个单词
            # 用 split() or [""] 兜底，即使返回空列表也不会下标越界
            _first_word = (match_str.split() or [""])[0]
            keyword = next((k for k in self.meme_keywords if k == _first_word), None)

        if not keyword or keyword in self.memes_disabled_list:
            if len(message_str) < 10:
                logger.info(f"[memelite_rs] 未匹配关键词: '{message_str}' fuzzy={self.fuzzy_match}")
            return

        # 匹配meme
        meme = self._find_meme(keyword)
        if not meme:
            yield event.plain_result("未找到相关meme")
            return

        # v2.0.8: 检测是否@了别人 —— 此类消息会被后续唤醒类插件终止传播，
        # 本插件需抢先处理并主动立即发送（At段 + 纯文本<@openid>双通道检测）
        _at_others = False
        try:
            _self_id = str(event.get_self_id())
            _sender_id = str(event.get_sender_id())
            for _seg in event.get_messages():
                if isinstance(_seg, Comp.At):
                    _qq = str(_seg.qq)
                    if _qq != _self_id and _qq != "all":
                        _at_others = True
                        break
            if not _at_others:
                for _seg in event.get_messages():
                    if isinstance(_seg, Comp.Plain):
                        for _m in re.finditer(r"<@([A-Z0-9]{20,})>", _seg.text):
                            _oid = _m.group(1)
                            if _oid != _self_id and _oid != _sender_id:
                                _at_others = True
                                break
                        if _at_others:
                            break
        except Exception:
            pass

        try:
            # 收集参数
            meme_images, texts, options = await self._get_parms(event, keyword, meme)

            # 素材不足提前告知（头像也取不到时给用户明确指引，而不是直接报错）
            params = meme.info.params
            if len(meme_images) < params.min_images:
                logger.warning(
                    f"[memelite_rs] 素材不足(meme={keyword}): 需要{params.min_images}张图, 实际{len(meme_images)}张"
                )
                _hint = (
                    f"「{keyword}」至少需要 {params.min_images} 张图片……"
                    "直接发一张图、@一个人，或引用带图的消息再试试？"
                )
                if _at_others:
                    await event.send(event.plain_result(_hint))
                    event.stop_event()
                    return
                yield event.plain_result(_hint)
                return

            # 合成表情
            image: bytes | None = await self._meme_generate(meme, meme_images, texts, options)

            # 生成失败兜底：绝不让 None 流进 fromBytes（否则必现 TypeError）
            if not image:
                logger.error(f"[memelite_rs] 生成返回空(meme={keyword})")
                yield event.plain_result("生成失败……素材或资源出了点问题，稍后再试一次？")
                return

            # 压缩图片
            if self.is_compress_image:
                try:
                    image = self.compress_image(image) or image
                except:  # noqa: E722
                    pass

            # 发送图片
            chain = [Comp.Image.fromBytes(image)]
            if _at_others:
                # @别人的消息：主动立即发送并终止传播，防止被后续插件吞掉
                await event.send(event.chain_result(chain))
                event.stop_event()
                return
            yield event.chain_result(chain)  # type: ignore
        except Exception as e:
            logger.error(f"[memelite_rs] 生成异常(meme={keyword}): {e}", exc_info=True)
            if _at_others:
                await event.send(event.plain_result(f"生成失败……{type(e).__name__}"))
                event.stop_event()
                return
            yield event.plain_result(f"生成失败……{type(e).__name__}")

    def _find_meme(self, keyword: str) -> Meme | None:
        """根据关键词寻找meme"""
        for meme in self.memes:
            if keyword == meme.key or any(k == keyword for k in meme.info.keywords):
                return meme

    async def _load_image_segment(self, seg) -> bytes | None:
        """从图片消息段的 url/file 读取图片字节。

        兼容:
        - QQ官方适配器: url 为空, file 是 https URL (Image.fromURL)
        - AstrBot 预处理阶段: url/file 被替换为本地临时文件路径
        - file:// URI 与 base64:// / data:image 数据
        """
        refs = [getattr(seg, "url", None), getattr(seg, "file", None)]
        for ref in refs:
            if not ref:
                continue
            if isinstance(ref, (bytes, bytearray)):
                return bytes(ref)
            if not isinstance(ref, str):
                continue
            ref = ref.strip()
            if not ref:
                continue
            if ref.startswith(("http://", "https://")):
                data = await self._download_image(ref)
                if data:
                    return data
                continue
            if ref.startswith("base64://"):
                try:
                    data = base64.b64decode(ref[len("base64://") :])
                    if data:
                        return data
                except Exception:
                    pass
                continue
            if ref.startswith("data:image"):
                try:
                    data = base64.b64decode(ref.split(",", 1)[1])
                    if data:
                        return data
                except Exception:
                    pass
                continue
            if ref.startswith("file://"):
                try:
                    path = unquote(urlparse(ref).path)
                    if os.path.isfile(path):
                        with open(path, "rb") as fp:
                            data = fp.read()
                        if data:
                            return data
                except Exception:
                    pass
                continue
            # 本地文件路径 (预处理阶段落盘的临时图片)
            try:
                if os.path.isfile(ref):
                    with open(ref, "rb") as fp:
                        data = fp.read()
                    if data:
                        return data
                    continue
            except Exception:
                pass
            # 兜底: 裸 base64 字符串
            try:
                data = base64.b64decode(ref)
                if data:
                    return data
            except Exception:
                continue
        return None

    async def _get_parms(self, event: AstrMessageEvent, keyword: str, meme: Meme):
        """收集参数"""
        meme_images: list[MemeImage] = []
        texts: List[str] = []
        options: dict[str, Union[bool, str, int, float]] = {}

        params = meme.info.params
        min_images: int = params.min_images  # noqa: F841
        max_images: int = params.max_images
        min_texts: int = params.min_texts
        max_texts: int = params.max_texts
        default_texts: list[str] = params.default_texts

        messages = event.get_messages()
        send_id: str = event.get_sender_id()
        self_id: str = event.get_self_id()
        sender_name: str = str(event.get_sender_name())

        target_ids: list[str] = []
        target_names: list[str] = []

        # v2.0.8: 语序规则 —— At在关键词之前=At者是施动者(发送者受动)；At在后=At者是受动者
        at_before_keyword: bool = False
        msg_text = str(event.get_message_str() or "")
        _kw_pos = msg_text.find(keyword)
        for _seg in messages:
            if isinstance(_seg, Comp.At) and str(_seg.qq) != "all":
                _at_pos = msg_text.find(f"<@{str(_seg.qq)}>")
                if _at_pos >= 0 and _kw_pos >= 0:
                    at_before_keyword = _at_pos < _kw_pos
                break
        at_img_ids: set[int] = set()  # 来自At收集的头像标记(用于位置重排)
        img_ids: set[int] = set()  # 来自图片消息的真实图片标记(图片优先, 头像兜底)

        async def _process_segment(_seg, name):
            """从消息段中获取参数"""
            if isinstance(_seg, Comp.Image):
                file_content = await self._load_image_segment(_seg)
                if file_content:
                    meme_images.append(MemeImage(name, file_content))
                    img_ids.add(id(meme_images[-1]))

            elif isinstance(_seg, Comp.At):
                seg_qq = str(_seg.qq)
                # v2.0.8: @谁就用谁的头像（包括@bot自己），仅排除@全体成员
                if seg_qq != "all":
                    target_ids.append(seg_qq)
                    # v2.0.8: @的是bot自己时记下其openid（v2裸消息的self_id是appid，bot openid只能从@bot消息学习）
                    if len(seg_qq) > 20 and seg_qq == str(event.get_self_id()):
                        self._remember_bot_openid(event.get_platform_id() or "__default__", seg_qq)
                    if at_avatar := await self.get_avatar(event, seg_qq):
                        at_name = seg_qq  # 先拿不到昵称就用openid兜底
                        meme_images.append(MemeImage(at_name, at_avatar))
                        at_img_ids.add(id(meme_images[-1]))
                        # 从消息平台获取At者的额外参数
                        if result := await self._get_extra(event, target_id=seg_qq):
                            nickname, sex = result
                            options["name"], options["gender"] = nickname, sex
                            meme_images[-1] = MemeImage(nickname, at_avatar)
                        target_names.append(at_name)

            elif isinstance(_seg, Comp.Plain):
                plains: list[str] = _seg.text.strip().split()
                for text in plains:
                    if text not in self.prefix and text != self.prefix + keyword:
                        texts.append(text)

        # 如果有引用消息，也遍历之
        reply_seg = next((seg for seg in messages if isinstance(seg, Comp.Reply)), None)
        if reply_seg and reply_seg.chain:
            for seg in reply_seg.chain:
                await _process_segment(seg, "这家伙")

        # 遍历原始消息段落
        for seg in messages:
            await _process_segment(seg, sender_name)

        # QQ官方Bot的@只在纯文本里，没有At段 → 从文本提取 <@openid>
        if not target_ids:
            fallback_at = re.compile(r"<@([A-Z0-9]{20,})>")
            for seg in messages:
                if isinstance(seg, Comp.Plain):
                    for m in fallback_at.finditer(seg.text):
                        at_openid = m.group(1)
                        # v2.0.8: 文本形态的@同样生效（含@bot），仅排除@自己
                        if at_openid != send_id:
                            target_ids.append(at_openid)
                            if at_avatar := await self.get_avatar(event, at_openid):
                                meme_images.append(MemeImage(at_openid, at_avatar))
                                at_img_ids.add(id(meme_images[-1]))

        # 从消息平台获取发送者的额外参数
        if not target_ids:
            if result := await self._get_extra(event, target_id=send_id):
                nickname, sex = result
                options["name"], options["gender"] = nickname, sex
                target_names.append(nickname)

        if not target_names:
            target_names.append(sender_name)

        # ---- 图片优先: 引用的图片 / 随消息发出的图片优先用于制作, 头像只做兜底 ----
        real_images = [i for i in meme_images if id(i) in img_ids]
        if real_images:
            # 有真实图片时不再用 @头像 顶替; 头像仅在图片数量不足 max_images 时补位
            meme_images = real_images[:max_images]
            at_img_ids.clear()
            if len(meme_images) < max_images:
                if use_avatar := await self.get_avatar(event, send_id):
                    meme_images.append(MemeImage(sender_name, use_avatar))
            if len(meme_images) < max_images:
                bot_avatar = await self._get_bot_avatar(event)
                if not bot_avatar:
                    await asyncio.sleep(0.6)
                    bot_avatar = await self._get_bot_avatar(event)
                if bot_avatar:
                    meme_images.append(MemeImage("我", bot_avatar))
            meme_images = meme_images[:max_images]
        else:
            # ---- v2.0.8: 按At与关键词的相对位置组装头像顺序 ----
            # 语序: 施动者在动词(关键词)前, 受动者在后
            #   摸摸 @A → 我摸A → 单图=A;          双图=[我, A]
            #   @A 摸摸 → A摸我 → 单图=我(发送者); 双图=[A, 我]
            if max_images >= 2 and at_img_ids:
                # 双图meme(如击剑): 施动者在左, 受动者在右
                at_part = [i for i in meme_images if id(i) in at_img_ids]
                rest = [i for i in meme_images if id(i) not in at_img_ids]
                meme_images = (at_part + rest) if at_before_keyword else (rest + at_part)
                if len(meme_images) < max_images:
                    if use_avatar := await self.get_avatar(event, send_id):
                        if at_before_keyword:
                            meme_images.append(MemeImage(sender_name, use_avatar))
                        else:
                            meme_images.insert(0, MemeImage(sender_name, use_avatar))
            else:
                if at_img_ids and at_before_keyword:
                    # 单图meme且At在前: At者是施动者, 受动者=发送者 → 丢弃At头像改用sender
                    meme_images = [i for i in meme_images if id(i) not in at_img_ids]
            # 素材仍不足时的兜底: 依次补发送者、bot头像
            if len(meme_images) < max_images:
                if use_avatar := await self.get_avatar(event, send_id):
                    meme_images.insert(0, MemeImage(sender_name, use_avatar))
            if len(meme_images) < max_images:
                bot_avatar = await self._get_bot_avatar(event)
                if not bot_avatar:
                    # Bot头像偶发下载失败: 等待后重试一次, 避免裸发双人meme误报素材不足
                    await asyncio.sleep(0.6)
                    bot_avatar = await self._get_bot_avatar(event)
                if bot_avatar:
                    meme_images.insert(0, MemeImage("我", bot_avatar))
            meme_images = meme_images[:max_images]

        # 确保文本数量在min_texts到max_texts之间(文本参数足够即可)
        if len(texts) < min_texts and target_names:
            texts.extend(target_names)
        if len(texts) < min_texts and default_texts:
            texts.extend(default_texts)
        texts = texts[:max_texts]

        return meme_images, texts, options

    async def _get_bot_avatar(self, event: AstrMessageEvent) -> bytes | None:
        """获取 QQ 官方 Bot 自己的头像图片。按 platform_id 缓存 avatar URL。

        兼容:
        - 旧版核心官方适配器: 通过 @me 接口获取头像 URL
        - V2 插件适配器:      用 AppID + 自身 openid 拼官方头像模板 URL
        """
        platform_id = event.get_platform_id() or "__default__"

        if platform_id in self._cached_bot_avatar_url:
            url = self._cached_bot_avatar_url[platform_id]
            data = await self._download_image(url)
            if data:
                return data
            del self._cached_bot_avatar_url[platform_id]

        old_types: tuple = ()
        try:
            from astrbot.core.platform.sources.qqofficial_webhook.qo_webhook_adapter import QQOfficialWebhookPlatformAdapter  # type: ignore
            from astrbot.core.platform.sources.qqofficial.qqofficial_platform_adapter import QQOfficialPlatformAdapter  # type: ignore
            old_types = (QQOfficialPlatformAdapter, QQOfficialWebhookPlatformAdapter)
        except ImportError:
            logger.warning("[memelite_rs] 官方QQ适配器模块不可用，Bot头像走模板回退")

        # 旧版适配器: @me 接口
        for p in self._iter_platform_insts():
            try:
                if platform_id and p.meta().id != platform_id:
                    continue
            except Exception:
                continue
            if old_types and isinstance(p, old_types):
                try:
                    client = getattr(p, "client", None)
                    if client and hasattr(client, "api"):
                        user = await client.api.me()
                        if user and (url := user.get("avatar")):
                            self._cached_bot_avatar_url[platform_id] = url
                            logger.info("[memelite_rs] Bot avatar URL cached (from @me)")
                            data = await self._download_image(url)
                            if data:
                                logger.info("[memelite_rs] Bot avatar OK (@me)")
                                return data
                except Exception as e:
                    logger.warning(f"[memelite_rs] Bot avatar @me failed: {e}")

            # V2 插件适配器: 头像模板 + 自身 openid
            try:
                robot = getattr(getattr(p, "identity", None), "robot", None)
                appid = str(getattr(robot, "appid", "") or "")
                if appid:
                    bot_openid = await self._get_bot_openid(event)
                    if bot_openid:
                        url = _AVATAR_TEMPLATE.format(
                            appid=quote(appid, safe=""),
                            member_openid=quote(bot_openid, safe=""),
                        )
                        data = await self._download_image(url)
                        if data:
                            self._cached_bot_avatar_url[platform_id] = url
                            logger.info("[memelite_rs] Bot avatar OK (v2 avatar template)")
                            return data
            except Exception as e:
                logger.warning(f"[memelite_rs] Bot avatar v2 template failed: {e}")

        return None

    @staticmethod
    async def _meme_generate(
        meme: Meme, meme_images: list[MemeImage], texts: list[str], options
    ) -> bytes:
        """向meme生成器发出请求，返回生成的图片"""

        # 将同步函数运行在默认的线程池中
        result = await asyncio.to_thread(meme.generate, meme_images, texts, options)

        if result is None:
            logger.error("返回内容为空")
        elif isinstance(result, ImageDecodeError):
            logger.error(f"图片解码出错：{result.error}")
        elif isinstance(result, ImageEncodeError):
            logger.error(f"图片编码出错：{result.error}")
        elif isinstance(result, ImageAssetMissing):
            logger.error(f"缺少图片资源：{result.path}")
        elif isinstance(result, DeserializeError):
            logger.error(f"表情选项解析出错：{result.error}")
        elif isinstance(result, ImageNumberMismatch):
            num = (
                f"{result.min} ~ {result.max}"
                if result.min != result.max
                else str(result.min)
            )
            logger.error(f"图片数量不符，应为 {num}，实际传入 {result.actual}")
        elif isinstance(result, TextNumberMismatch):
            num = (
                f"{result.min} ~ {result.max}"
                if result.min != result.max
                else str(result.min)
            )
            logger.error(f"文字数量不符，应为 {num}，实际传入 {result.actual}")
        elif isinstance(result, TextOverLength):
            text = result.text
            repr = text if len(text) <= 10 else (text[:10] + "...")
            logger.error(f"文字过长：{repr}")
        elif isinstance(result, MemeFeedback):
            logger.error(result.feedback)

        if not isinstance(result, bytes):
            return None

        return result

    @staticmethod
    async def _get_extra(event: AstrMessageEvent, target_id: str):
        """从消息平台获取参数"""
        if event.get_platform_name() == "aiocqhttp":
            from astrbot.core.platform.sources.aiocqhttp.aiocqhttp_message_event import (
                AiocqhttpMessageEvent,
            )

            assert isinstance(event, AiocqhttpMessageEvent)
            client = event.bot
            user_info = await client.get_stranger_info(user_id=int(target_id))
            raw_nickname = user_info.get("nickname")
            nickname = str(raw_nickname if raw_nickname is not None else "Unknown")
            sex = user_info.get("sex")
            return nickname, sex
        # TODO 适配更多消息平台

    @staticmethod
    def compress_image(image: bytes, max_size: int = 512) -> bytes | None:
        """压缩静态图片或GIF到max_size大小"""
        try:
            # 将输入的bytes加载为图片
            img = Image.open(io.BytesIO(image))
            output = io.BytesIO()

            if img.format == "GIF":
                return
            else:
                # 如果是静态图片，检查尺寸并压缩
                if img.width > max_size or img.height > max_size:
                    img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
                # 保存处理后的图片到内存中的BytesIO对象
                img.save(output, format=img.format)

            # 返回处理后的图片数据（bytes）
            return output.getvalue()

        except Exception as e:
            raise ValueError(f"图片压缩失败: {e}")

    # ---- 工具方法 ----

    def _iter_platform_insts(self):
        """迭代当前所有平台适配器实例（dict/list 两种形态都兼容）。"""
        platform_insts = self.context.platform_manager.platform_insts
        if isinstance(platform_insts, dict):
            platform_insts = platform_insts.values()
        return list(platform_insts or [])

    def _get_appid(self, platform_id: str = "") -> str:
        """获取当前平台适配器的QQ机器人AppID。支持多机器人。

        兼容:
        - 旧版核心官方适配器 (QQOfficialPlatformAdapter / QQOfficialWebhookPlatformAdapter)
        - V2 插件适配器       (identity.robot.appid, 鸭子类型识别, 不做硬 import)
        """
        old_types: tuple = ()
        try:
            from astrbot.core.platform.sources.qqofficial_webhook.qo_webhook_adapter import QQOfficialWebhookPlatformAdapter  # type: ignore
            from astrbot.core.platform.sources.qqofficial.qqofficial_platform_adapter import QQOfficialPlatformAdapter  # type: ignore
            old_types = (QQOfficialPlatformAdapter, QQOfficialWebhookPlatformAdapter)
        except ImportError:
            logger.warning("[memelite_rs] 官方QQ适配器模块不可用，改用鸭子类型识别AppID")

        for p in self._iter_platform_insts():
            try:
                if platform_id and p.meta().id != platform_id:
                    continue
            except Exception:
                continue
            appid = ""
            if old_types and isinstance(p, old_types):
                appid = getattr(p, "appid", "") or getattr(p, "qqofficial_appid", "") or ""
            if not appid:
                # V2 插件适配器: adapter.identity.robot.appid
                robot = getattr(getattr(p, "identity", None), "robot", None)
                appid = str(getattr(robot, "appid", "") or "")
            if not appid:
                appid = str(getattr(p, "appid", "") or "")
            if appid:
                logger.info(f"[memelite_rs] AppID={appid[:8]}... (platform={p.meta().name})")
                return str(appid)
        logger.warning("[memelite_rs] AppID未找到")
        return ""

    _cached_bot_openid: dict[str, str] = {}
    _cached_bot_avatar_url: dict[str, str] = {}

    def _remember_bot_openid(self, platform_id: str, openid: str) -> None:
        """记忆并持久化bot的member_openid（v2平台裸消息拿不到，只能从@bot消息学习）"""
        try:
            self._cached_bot_openid[platform_id] = openid
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".bot_openid_cache.json")
            try:
                with open(path, "r", encoding="utf-8") as f:
                    store = json.load(f)
            except Exception:
                store = {}
            if store.get(platform_id) != openid:
                store[platform_id] = openid
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(store, f)
        except Exception:
            pass

    async def _get_bot_openid(self, event: AstrMessageEvent) -> str:
        """获取 QQ 官方 Bot 在群里的 member_openid。按 platform_id 缓存。

        优先从消息事件中提取（bot 被 @ 时 mentions 携带），其次通过 @me 接口。
        """
        platform_id = event.get_platform_id() or "__default__"
        if platform_id in self._cached_bot_openid:
            return self._cached_bot_openid[platform_id]

        # 方式0: 本地持久化缓存（历史@bot消息学到过，重载/重启不丢）
        try:
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".bot_openid_cache.json")
            with open(path, "r", encoding="utf-8") as f:
                stored = (json.load(f) or {}).get(platform_id, "")
            if stored and len(stored) > 20:
                self._cached_bot_openid[platform_id] = stored
                logger.info(f"[memelite_rs] Bot openid={stored[:8]}... (from local cache, platform={platform_id})")
                return stored
        except Exception:
            pass

        # 方式1: 从当前消息事件中提取（bot被@时self_id就是member_openid）
        raw_self = (event.get_self_id() or "").strip()
        if raw_self and raw_self not in ("qq_official", "unknown_selfid") and len(raw_self) > 20:
            self._remember_bot_openid(platform_id, raw_self)
            logger.info(f"[memelite_rs] Bot openid={raw_self[:8]}... (from event.self_id, platform={platform_id})")
            return raw_self

        # 方式2: 从原始payload的mentions中提取 bot 自己的 member_openid
        try:
            raw_msg = getattr(event, "message_obj", None)
            if raw_msg is not None:
                raw_payload = getattr(raw_msg, "raw_message", None)
                mentions = getattr(raw_payload, "mentions", None) or []
                for m in mentions:
                    if getattr(m, "is_you", False) and (mid := getattr(m, "id", None)):
                        mid = str(mid)
                        if len(mid) > 20:
                            self._remember_bot_openid(platform_id, mid)
                            logger.info(f"[memelite_rs] Bot openid={mid[:8]}... (from mentions, platform={platform_id})")
                            return mid
        except Exception:
            pass

        # 方式2.6: v2平台借旧适配器的@me头像URL解析openid（同appid下openid一致）
        try:
            from astrbot.core.platform.sources.qqofficial_webhook.qo_webhook_adapter import QQOfficialWebhookPlatformAdapter  # type: ignore
            from astrbot.core.platform.sources.qqofficial.qqofficial_platform_adapter import QQOfficialPlatformAdapter  # type: ignore
            _old = (QQOfficialPlatformAdapter, QQOfficialWebhookPlatformAdapter)
            for p in self._iter_platform_insts():
                if not isinstance(p, _old):
                    continue
                client = getattr(p, "client", None)
                if client and hasattr(client, "api"):
                    user = await client.api.me()
                    url = str(user.get("avatar") or "") if user else ""
                    m2 = re.search(r"/qqapp/\d+/([A-Za-z0-9]{16,})/", url)
                    if m2:
                        self._remember_bot_openid(platform_id, m2.group(1))
                        logger.info(f"[memelite_rs] Bot openid={m2.group(1)[:8]}... (from v1 @me avatar URL)")
                        return m2.group(1)
        except Exception:
            pass

        # 方式3: @me 接口兜底（仅旧版核心官方适配器；V2 的自身 openid 走方式1/2）
        try:
            from astrbot.core.platform.sources.qqofficial_webhook.qo_webhook_adapter import QQOfficialWebhookPlatformAdapter  # type: ignore
            from astrbot.core.platform.sources.qqofficial.qqofficial_platform_adapter import QQOfficialPlatformAdapter  # type: ignore
            old_types = (QQOfficialPlatformAdapter, QQOfficialWebhookPlatformAdapter)
        except ImportError:
            logger.warning("[memelite_rs] 官方QQ适配器模块不可用，跳过 @me 获取Bot openid")
            return ""

        for p in self._iter_platform_insts():
            if platform_id and p.meta().id != platform_id:
                continue
            if isinstance(p, old_types):
                try:
                    client = getattr(p, "client", None)
                    if client and hasattr(client, "api"):
                        user = await client.api.me()
                        logger.info(f"[memelite_rs] @me raw: { {k: (v[:16]+'...' if isinstance(v,str) and len(v)>16 else v) for k,v in user.items()} }")
                        if user and (uid := user.get("union_openid") or user.get("id")):
                            self._cached_bot_openid[platform_id] = uid
                            logger.info(f"[memelite_rs] Bot openid={uid[:8]}... (from @me, platform={platform_id}, field={'union_openid' if user.get('union_openid') else 'id'})")
                            return self._cached_bot_openid[platform_id]
                except Exception as e:
                    logger.warning(f"[memelite_rs] @me 接口失败: {e}")

        return ""

    @staticmethod
    def _is_qq_official(event: AstrMessageEvent) -> bool:
        """识别 QQ 官方 Bot 平台。

        兼容:
        - 旧版核心官方适配器: qq_official / qq_official_webhook
        - V2 插件适配器:     qq_official_v2 / qq_official_v2_webhook
        """
        name = str(event.get_platform_name() or "").strip().lower()
        return name in (
            "qq_official",
            "qqofficial",
            "qq_official_webhook",
            "qq_official_v2",
            "qq_official_v2_webhook",
        )

    # ---- 下载 ----

    async def _download_image(self, url: str) -> bytes | None:
        """下载图片，带超时。"""
        try:
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
                async with session.get(url) as resp:
                    if resp.status != 200:
                        logger.info(f"[memelite_rs] HTTP {resp.status}: {url[:60]}")
                        return None
                    data = await resp.read()
                    if not data:
                        logger.info(f"[memelite_rs] empty body: {url[:60]}")
                        return None
                    return data
        except Exception as e:
            logger.info(f"[memelite_rs] 下载失败: {e}")
            return None

    @staticmethod
    async def download_image(url: str) -> bytes | None:
        """下载图片（公开接口，供 _get_parms 使用）。"""
        try:
            async with aiohttp.ClientSession() as client:
                response = await client.get(url)
                img_bytes = await response.read()
                return img_bytes
        except Exception as e:
            logger.error(f"图片下载失败: {e}")
            return None

    # ---- 头像获取 ----

    async def _qq_official_native_avatar_url(self, user_id: str, event: AstrMessageEvent) -> str | None:
        """通过 bot 平台适配层原生 API 获取头像 URL。"""
        bot = getattr(event, "bot", None)
        if not bot:
            return None
        try:
            url = await bot.get_user_avatar_url(user_id)
            if url:
                return url
        except (AttributeError, TypeError):
            pass
        return None

    @staticmethod
    def _extract_avatar_from_payload(event: AstrMessageEvent, user_id: str) -> str | None:
        """从QQ官方Bot消息payload提取avatar URL。"""
        msg_obj = getattr(event, "message_obj", None)
        raw_msg = getattr(msg_obj, "raw_message", None)
        if not raw_msg:
            return None
        raw = getattr(raw_msg, "raw_data", None)
        if isinstance(raw, dict) and isinstance(raw.get("d"), dict):
            raw = raw["d"]  # qq_official_v2 载荷为 {"t":..., "d":{...}} 嵌套结构
        if not isinstance(raw, dict):
            return None

        # author.avatar = 发送者头像
        author = raw.get("author") or {}
        if isinstance(author, dict):
            aid = str(author.get("member_openid", "") or author.get("id", "") or "")
            avatar = str(author.get("avatar", "") or "").strip()
            if aid == user_id and avatar:
                return avatar

        # mentions[].avatar = @对象头像
        mentions = raw.get("mentions") or []
        if isinstance(mentions, list):
            for m in mentions:
                if isinstance(m, dict):
                    mid = str(m.get("member_openid", "") or m.get("id", "") or "")
                    avatar = str(m.get("avatar", "") or "").strip()
                    if mid == user_id and avatar:
                        return avatar
        return None

    async def get_avatar(self, event: AstrMessageEvent, user_id: str) -> bytes | None:
        """获取用户头像。aiocqhttp走qlogo，QQ官方Bot走payload→原生API→qlogo三级回退。"""
        if not user_id:
            return None

        # aiocqhttp: QQ号 → qlogo.cn
        if user_id.isdigit():
            url = f"https://q4.qlogo.cn/headimg_dl?dst_uin={user_id}&spec=640"
            return await self._download_image(url)

        # QQ官方Bot
        if self._is_qq_official(event):
            # 方式1: payload avatar
            avatar_url = self._extract_avatar_from_payload(event, user_id)
            if avatar_url:
                data = await self._download_image(avatar_url)
                if data:
                    logger.info(f"[memelite_rs] avatar OK (payload): uid={user_id[:8]}...")
                    return data

            # 方式2: 原生API
            native_url = await self._qq_official_native_avatar_url(user_id, event)
            if native_url:
                data = await self._download_image(native_url)
                if data:
                    logger.info(f"[memelite_rs] avatar OK (native): uid={user_id[:8]}...")
                    return data

            # 方式3: qlogo回退
            appid = self._get_appid(platform_id=event.get_platform_id())
            if appid:
                url = _AVATAR_TEMPLATE.format(
                    appid=quote(appid, safe=""),
                    member_openid=quote(user_id, safe=""),
                )
                data = await self._download_image(url)
                if data:
                    logger.info(f"[memelite_rs] avatar OK (qlogo): uid={user_id[:8]}...")
                    return data

            logger.warning(f"[memelite_rs] avatar FAIL: uid={user_id[:16]}")
            return None

        return None
