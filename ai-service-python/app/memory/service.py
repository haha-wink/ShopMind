import asyncio
import difflib
import hashlib
import json
import logging
import math
import re
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import Settings
from app.embeddings import EmbeddingClient
from app.llm import LlmClient
from app.memory.crypto import MemoryCipher
from app.memory.models import LongMemory, MemoryCandidate, MemoryCommand, MemoryDecision, ShortMemory
from app.memory.store import MemoryStore
from app.prompts import build_memory_extract_messages

logger = logging.getLogger(__name__)

# ---------- PII / 敏感信息（最小化 + 加密） ----------
MOBILE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
ID_CARD_RE = re.compile(r"(?<![\dA-Za-z])(\d{4})\d{10,12}([\dXx]{3,4})(?![\dA-Za-z])")
BANK_CARD_RE = re.compile(r"(?<![\dA-Za-z])(\d{4})\d{8,11}(\d{4})(?![\dA-Za-z])")
ADDRESS_RE = re.compile(r"((?:住址|地址|家住|住在|收货地址)(?:是|在|为)?[：:\s]?)([\u4e00-\u9fffA-Za-z0-9\-]{2,40})")
SENSITIVE_WORDS = ("手机号", "电话", "身份证", "银行卡", "住址", "地址", "家住", "收货地址", "密码")
# P7 画像/称呼频繁更替降级窗口：24h 内同一主题冲突判定
PROFILE_AUDIT_WINDOW = timedelta(hours=24)

# ---------- 记忆查询 / 指令识别 ----------
NAME_QUERY_RE = re.compile(
    r"(我(?:到底|究竟)?叫(?:什么|啥|谁)|我的名字(?:是什么|叫啥|是啥)?|我的(?:称呼|昵称)(?:是什么|叫啥|是啥)?"
    r"|记得我叫什么|知道我(?:叫|的名字)|我叫什么来着)"
)
PREFERENCE_QUERY_RE = re.compile(
    r"(我喜欢(?:什么|啥|干什么|做什么)|我偏好什么"
    r"|我的(?:偏好|喜好)(?:是什么|有哪些|呢|呀|啊)?(?=$|[？?。！!])"
    r"|我(?:之前|平时|现在)?的喜好(?:是什么|有哪些|呢|呀|啊)?(?=$|[？?。！!])"
    r"|你(?:还)?记得我(?:的)?(?:喜欢|偏好|称呼|名字|昵称)"
    r"|关于我的(?:记忆|偏好|信息)|我的(?:昵称|称呼)(?:是什么|叫啥)?)"
)
MEMORY_QUERY_RE = re.compile(
    r"((?:之前|刚才|刚刚|前面|上面|此前).{0,4}(?:问|说|聊|提)过?.{0,2}(?:什么|啥|哪些|内容))"
    r"|(?:问过什么|说了什么|聊了什么)"
    r"|(?:还记得.{0,6}(?:我|之前))"
)
GENERIC_MEMORY_QUERY_RE = re.compile(
    r"(你(?:还)?记得我什么|你(?:还)?记得关于我的什么|你对我有什么记忆|你还记得我吗|你记得我哪些)"
)
CLEAR_ALL_RE = re.compile(r"(清除|清空|删除|清掉|忘掉|忘记)(?:掉)?(?:我的|关于我的)?(?:所有|全部|一切)?(?:长期)?记忆")
FORGET_SUFFIX_RE = re.compile(
    r"(忘掉|忘记|删掉|删除|清掉|清除)(?:关于)?(?:我的)?(.{1,30}?)(?:的)?(?:记忆|信息|偏好|记录)"
)
FORGET_MINE_RE = re.compile(r"(忘掉|忘记|删掉|删除)(?:关于)?我的(.{1,20})")
REMEMBER_RE = re.compile(
    r"^(?:请|麻烦|你|你要|帮我|请帮我|以后|今后|要|记得)*记住[：:，,\s]*(.+)$"
)
REMEMBER_INLINE_RE = re.compile(r"(?:请|麻烦|帮我|你要|以后|今后)记住[：:，,\s]*(.+)")
NICKNAME_EXTRACT_RE = re.compile(
    r"(?:(?:我(?:现在|以后|今后)?(?:叫|改名为|改名叫))|(?:我的名字(?:是|叫))|(?:你可以叫我)|(?:叫我))"
    r"\s*([\u4e00-\u9fa5A-Za-z0-9_]{1,12})"
)
RECALLED_NAME_RE = NICKNAME_EXTRACT_RE
NAME_STOPWORDS = {"什么", "啥", "什麼", "谁", "哪", "哪个", "哪些", "什么名字", "名字", "吗", "呢", "现在", "以后"}
PREFERENCE_CLAUSE_RE = re.compile(
    r"(?P<neg>不(?:太|怎么)?)?(?:喜欢|偏好|偏爱|爱用|常用|习惯用)"
    r"(?P<value>[^，。,.!?！？;；\n]{1,40}?)"
    r"(?=(?:不(?:太|怎么)?)?(?:喜欢|偏好|偏爱|爱用|常用|习惯用)|[，。,.!?！？;；\n]|$)"
)
CLAUSE_SPLIT_RE = re.compile(r"[，,。；;！!？?\n]+")
PREFERENCE_OBJECT_VERBS_RE = re.compile(r"^(?:打|看|听|玩|读|写|穿|用|吃|喝|学|学习|练|练习|逛|买|做|去|追|养|种)")
PREFERENCE_TOPIC_PREFIX_RE = re.compile(
    r"^(?:去|看|阅读|读|听|玩|用|吃|喝|穿|买|做|写|打|学|学习|练|练习|逛|收藏|追|养|种)+"
)
TOPIC_NOISE_RE = re.compile(r"(?:方面|相关|之类|等等|这些|那些)的?|(?<=[\u4e00-\u9fff])类")
TOPIC_ALIASES = {
    "户外活动": "户外运动",
    "户外": "户外运动",
    "书籍": "书籍",
}
PREFERENCE_VALUE_STOPWORDS = {"你", "我", "他", "她", "它", "你们", "这个", "那个", "这些", "那些"}
EVENT_EXTRACT_RE = re.compile(r"我(?:刚|最近|昨天|今天|前天)?(?:买|购买|下单了?)(?:了)?([^，。,.!?！？;；\n]{1,30})")
QUERY_VALUE_RE = re.compile(r"^(?:什么|啥|哪|哪些|哪个|谁|吗|呢)")
TRAILING_PARTICLES_RE = re.compile(r"[\s啊呀呢哦吧啦的嘛～~!！。.]*$")
PRODUCT_ALIASES = (
    ("蓝牙耳机", "耳机"),
    ("降噪耳机", "耳机"),
    ("耳机", "耳机"),
    ("智能手环", "手环"),
    ("手环", "手环"),
    ("移动电源", "充电宝"),
    ("充电宝", "充电宝"),
    ("机械键盘", "机械键盘"),
    ("键盘", "机械键盘"),
    ("双肩包", "双肩包"),
    ("背包", "双肩包"),
    ("书包", "双肩包"),
    ("托特包", "托特包"),
    ("手提包", "托特包"),
    ("T恤", "T恤"),
    ("t恤", "T恤"),
    ("短袖", "T恤"),
    ("夹克", "夹克"),
    ("水壶", "运动水壶"),
    ("瑜伽垫", "瑜伽垫"),
    ("加湿器", "加湿器"),
    ("四件套", "四件套"),
    ("洁面乳", "洁面乳"),
    ("洗面奶", "洁面乳"),
    ("衣服", "服饰"),
    ("穿搭", "服饰"),
    ("服装", "服饰"),
    ("服饰", "服饰"),
)
TOKEN_STOPWORDS = {"关于", "我的", "记忆", "偏好", "信息", "记录", "事情", "的事", "那个", "这个"}
PREFERENCE_CUES = (
    "我喜欢",
    "我偏好",
    "我平时",
    "我一般",
    "我常",
    "我的偏好",
    "我的称呼",
    "我的昵称",
    "适合我",
    "给我推荐",
    "推荐",
    "还记得我",
    "记得我",
)


def mask_pii(text: str) -> tuple[str, bool]:
    masked = MOBILE_RE.sub(r"\1****\2", text)
    masked = ID_CARD_RE.sub(r"\1**********\2", masked)
    masked = BANK_CARD_RE.sub(r"\1********\2", masked)
    return masked, masked != text


def _mask_address(text: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        prefix, value = match.group(1), match.group(2)
        if len(value) <= 6:
            return f"{prefix}{value[:2]}****"
        return f"{prefix}{value[:6]}****"

    return ADDRESS_RE.sub(_replace, text)


def _minimize_sensitive(text: str) -> tuple[str, bool]:
    masked, changed = mask_pii(text)
    sensitive = changed or any(word in text for word in SENSITIVE_WORDS)
    if sensitive:
        masked = _mask_address(masked)
    return masked, sensitive


def _hash_key(prefix: str, value: str) -> str:
    return f"{prefix}:{hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]}"


def _preference_topic(value: str) -> str:
    """偏好主题归一：去掉开头动词（看/打/玩…）与“方面/之类”等噪声，用于稳定去重与互斥判断。"""
    text = _strip_particles(value)
    stripped = PREFERENCE_TOPIC_PREFIX_RE.sub("", text).strip()
    if stripped:
        text = stripped
    text = TOPIC_NOISE_RE.sub("", text)
    text = re.sub(r"\s+", "", text)
    text = _strip_particles(text) or _strip_particles(value)
    return TOPIC_ALIASES.get(text, text)


def _topic_token(value: str) -> str:
    core = _preference_topic(value)
    canonical = next((canon for alias, canon in PRODUCT_ALIASES if alias in value or alias in core), "")
    if canonical:
        return canonical
    return hashlib.sha1(core.encode("utf-8")).hexdigest()[:12]


PREFERENCE_REQUEST_TAIL_RE = re.compile(
    r"(?:帮我|给我|请帮我|请|麻烦|能|可以|想|然后|顺便)?(?:推荐|介绍|选购|看看|挑|选|买|找).*$"
)


PREFERENCE_CORE_ALIASES: tuple[tuple[str, str], ...] = (
    ("户外活动", "户外运动"),
    ("户外", "户外运动"),
    ("打游戏", "游戏"),
    ("玩游戏", "游戏"),
    ("游戏商品", "游戏"),
    ("游戏相关", "游戏"),
)


def _preference_core(content: str) -> str:
    """提取偏好核心主题（用于跨 key 的偏好反转/冲突判定与召回去矛盾）。"""
    text = (content or "").strip()
    text = re.sub(
        r"^(?:我)?(?:不(?:太|怎么)?)?(?:喜欢|偏好|偏爱|爱用|常用|习惯用)", "", text
    ).strip()
    text = PREFERENCE_REQUEST_TAIL_RE.sub("", text).strip()
    text = _strip_particles(text)
    topic = _preference_topic(text)
    core = topic or text
    for alias, canonical in PREFERENCE_CORE_ALIASES:
        if core == alias or alias in core:
            return canonical
    return core


def _preference_topics_overlap(left: str, right: str) -> bool:
    if not left or not right:
        return False
    if left == right or left in right or right in left:
        return min(len(left), len(right)) >= 2
    return False


def _is_preference_key(key: str) -> bool:
    return key.startswith(("preference:", "dislike:"))


def _question_signature(text: str) -> str:
    normalized = re.sub(r"[\s，。,.!?！？、；;：:~～…\"'“”‘’（）()]+", "", (text or "").lower())
    return normalized[:120]


def _question_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    if left == right:
        return 1.0
    if left in right or right in left:
        return min(len(left), len(right)) / max(len(left), len(right))
    return difflib.SequenceMatcher(None, left, right).ratio()


_ORDER_OR_TRACKING_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:SM\d{12}|(?:ZT|SF|YD|STO|JT|EMS)[A-Za-z0-9]{8,})(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_AFTER_SALE_TOPIC_HINTS = (
    "退货",
    "换货",
    "退款",
    "退钱",
    "退掉",
    "售后",
    "不想要",
    "保修",
    "质保",
    "维修",
    "坏了",
    "故障",
)


def _repeat_topic(text: str) -> str:
    """重复提问的语义主题（与 graph/nodes.py 的 _repeat_topic 保持一致）。"""
    message = text or ""
    if _ORDER_OR_TRACKING_RE.search(message):
        return ""
    if any(hint in message for hint in _AFTER_SALE_TOPIC_HINTS):
        return "after_sale"
    return ""


def _drop_conflicting_preferences(memories: list[LongMemory]) -> list[LongMemory]:
    """若存在某个不喜欢的主题，过滤掉同主题/近主题的“喜欢”记忆（自愈历史脏数据）。"""
    dislikes = [
        _preference_core(memory.content)
        for memory in memories
        if (memory.memory_key or "").startswith("dislike:")
    ]
    dislikes = [item for item in dislikes if item]
    if not dislikes:
        return memories
    result: list[LongMemory] = []
    for memory in memories:
        if (memory.memory_key or "").startswith("preference:"):
            core = _preference_core(memory.content)
            if core and any(_preference_topics_overlap(core, dislike) for dislike in dislikes):
                continue
        result.append(memory)
    return result


def _tokens(text: str) -> set[str]:
    lowered = (text or "").lower()
    tokens: set[str] = set()
    for word in re.findall(r"[a-z0-9]{2,}", lowered):
        tokens.add(word)
    for run in re.findall(r"[\u4e00-\u9fff]+", lowered):
        if len(run) == 1:
            tokens.add(run)
        for i in range(len(run) - 1):
            tokens.add(run[i : i + 2])
    return tokens


def keyword_score(query: str, memory: LongMemory) -> float:
    query_tokens = _tokens(query)
    if not query_tokens:
        return 0.0
    haystack = f"{memory.memory_key} {memory.memory_type} {memory.content}"
    overlap = len(query_tokens & _tokens(haystack)) / len(query_tokens)
    key_tail = (memory.memory_key or "").split(":")[-1]
    if key_tail and len(key_tail) >= 2 and key_tail in query:
        overlap = max(overlap, 0.8)
    return overlap


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=False))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    if norm == 0:
        return 0.0
    return dot / norm


def _condense(text: str, limit: int = 60) -> str:
    one_line = " ".join((text or "").split())
    if len(one_line) <= limit:
        return one_line
    return one_line[:limit] + "…"


def _strip_particles(value: str) -> str:
    return TRAILING_PARTICLES_RE.sub("", value or "").strip()


class MemoryService:
    """三级记忆中的短期/长期记忆读写、显式指令处理、召回与异步写入。"""

    def __init__(
        self,
        settings: Settings,
        store: MemoryStore,
        *,
        embedder: EmbeddingClient | None = None,
        llm: LlmClient | None = None,
        now_fn: Any | None = None,
    ) -> None:
        self._settings = settings
        self._store = store
        self._embedder = embedder
        self._llm = llm
        self._now_fn = now_fn or (lambda: datetime.now(UTC))
        secret = settings.memory_encryption_key or settings.internal_hmac_secret
        self._cipher = MemoryCipher(secret) if secret else None

    @property
    def enabled(self) -> bool:
        return bool(self._settings.memory_enabled)

    def _now(self) -> datetime:
        now = self._now_fn()
        return now if now.tzinfo is not None else now.replace(tzinfo=UTC)

    # ---------- 短期记忆 ----------
    async def load_short(self, conversation_id: str, user_id: str) -> ShortMemory | None:
        if not self.enabled or not conversation_id or not user_id:
            return None
        try:
            short = await asyncio.to_thread(self._store.get_short, conversation_id, user_id)
        except Exception as exc:  # noqa: BLE001 - 记忆读取失败不影响回答
            logger.warning("load short memory failed conversationId=%s: %s", conversation_id, exc)
            return None
        if short is not None and short.expires_at is not None and short.expires_at <= self._now():
            return None
        return short

    # ---------- 长期记忆读取 ----------
    async def _list_long(self, user_id: str) -> list[LongMemory]:
        try:
            return await asyncio.to_thread(self._store.list_long, user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("list long memory failed userId=%s: %s", user_id, exc)
            return []

    def _decrypt(self, memory: LongMemory) -> LongMemory | None:
        if not memory.sensitive:
            return memory
        if memory.content_enc is None or self._cipher is None:
            return None
        try:
            plaintext = self._cipher.decrypt(memory.content_enc)
        except Exception as exc:  # noqa: BLE001
            logger.warning("decrypt memory failed memoryId=%s: %s", memory.memory_id, exc)
            return None
        return replace(memory, content=plaintext)

    def _is_active(self, memory: LongMemory, now: datetime) -> bool:
        if memory.status != "ACTIVE":
            return False
        if memory.valid_until is not None and memory.valid_until <= now:
            return False
        if memory.valid_from is not None and memory.valid_from > now:
            return False
        if not memory.is_protected() and memory.expires_at is not None and memory.expires_at <= now:
            return False
        return True

    async def active_memories(self, user_id: str) -> list[LongMemory]:
        if not self.enabled or not user_id:
            return []
        now = self._now()
        rows = await self._list_long(user_id)
        result: list[LongMemory] = []
        for row in rows:
            if not self._is_active(row, now):
                continue
            decrypted = self._decrypt(row)
            if decrypted is not None:
                result.append(decrypted)
        return result

    async def _embed_one(self, text: str) -> list[float] | None:
        if self._embedder is None or not (text or "").strip():
            return None
        try:
            vectors = await self._embedder.embed([text])
        except Exception as exc:  # noqa: BLE001 - Embedding 失败降级关键词召回
            logger.warning("memory embedding failed: %s", exc)
            return None
        if not vectors:
            return None
        return vectors[0]

    def judge(self, message: str) -> MemoryDecision:
        """记忆判断：是否需要召回长期记忆（规则判断，避免每轮无谓消耗 Embedding）。"""
        text = (message or "").strip()
        if not text:
            return MemoryDecision(False, text, "empty")
        if self._recall_kind(text):
            return MemoryDecision(True, text, "recall_query")
        if "我" in text and any(cue in text for cue in PREFERENCE_CUES):
            return MemoryDecision(True, text, "personal_cue")
        return MemoryDecision(False, text, "no_personal_cue")

    async def recall(self, user_id: str, query: str, *, top_k: int | None = None) -> list[LongMemory]:
        if not self.enabled or not query.strip():
            return []
        memories = await self.active_memories(user_id)
        if not memories:
            return []
        # 画像不可靠（24h 内出现 UNSTABLE 更替）时，不主动引用称呼/偏好类画像记忆
        if await asyncio.to_thread(self._profile_unstable, user_id):
            memories = [
                memory
                for memory in memories
                if not (
                    memory.memory_type in ("nickname", "preference")
                    or memory.memory_key == "nickname"
                    or memory.memory_key.startswith(("preference:", "dislike:"))
                )
            ]
            if not memories:
                return []
        # 同一主题已明确“不喜欢”时，过滤掉历史遗留的矛盾“喜欢”记忆
        memories = _drop_conflicting_preferences(memories)
        limit = max(1, int(top_k or self._settings.memory_recall_top_k))
        threshold = float(self._settings.memory_recall_threshold)
        query_vec = await self._embed_one(query)
        scored: list[LongMemory] = []
        for memory in memories:
            score = 0.0
            if query_vec is not None and memory.embedding:
                score = max(score, cosine_similarity(query_vec, memory.embedding))
            score = max(score, keyword_score(query, memory))
            score = max(score, self._type_boost(query, memory))
            if score >= threshold:
                scored.append(replace(memory, score=score))
        scored.sort(key=lambda item: (item.score, item.updated_at or item.created_at or self._now()), reverse=True)
        result = scored[:limit]
        if result:
            try:
                await asyncio.to_thread(self._store.touch_long, user_id, [item.memory_id for item in result])
            except Exception as exc:  # noqa: BLE001
                logger.debug("touch long memory failed: %s", exc)
        return result

    @staticmethod
    def _type_boost(query: str, memory: LongMemory) -> float:
        if re.search(r"(我叫什么|我叫啥|名字|称呼|昵称)", query) and memory.memory_type == "nickname":
            return 1.0
        if re.search(r"(喜欢|偏好)", query) and memory.memory_type == "preference":
            return 0.85
        if GENERIC_MEMORY_QUERY_RE.search(query):
            return 0.6
        return 0.0

    # ---------- 显式指令识别与执行 ----------
    @staticmethod
    def _recall_kind(text: str) -> str:
        if NAME_QUERY_RE.search(text):
            return "name"
        if PREFERENCE_QUERY_RE.search(text):
            return "preference"
        if MEMORY_QUERY_RE.search(text):
            return "previous"
        if GENERIC_MEMORY_QUERY_RE.search(text):
            return "generic"
        return ""

    def parse_command(self, message: str) -> MemoryCommand | None:
        text = (message or "").strip()
        if not text or len(text) > 200:
            return None
        match = FORGET_SUFFIX_RE.search(text) or FORGET_MINE_RE.search(text)
        if match:
            target = _strip_particles(match.group(match.lastindex or 2) or "")
            if any(word in target for word in ("订单", "商品", "物流", "账号", "缓存", "文件", "数据", "消息")):
                return None
            if target in ("", "所有", "全部", "一切", "我的") or CLEAR_ALL_RE.search(text):
                return MemoryCommand("clear")
            return MemoryCommand("forget", target=target)
        if CLEAR_ALL_RE.search(text):
            return MemoryCommand("clear")
        remember = REMEMBER_RE.search(text) or REMEMBER_INLINE_RE.search(text)
        if remember:
            content = (remember.group(1) or "").strip(" ：:，,")
            if content and not content.endswith("吗") and content not in ("了", "吗", "呀"):
                return MemoryCommand("remember", content=content)
        kind = self._recall_kind(text)
        if kind:
            return MemoryCommand("recall", recall_kind=kind)
        return None

    async def execute_command(
        self,
        command: MemoryCommand,
        *,
        user_id: str,
        conversation_id: str,
        message: str,
        history: list[dict[str, str]],
        short_memory: ShortMemory | None = None,
    ) -> str:
        if command.action == "remember":
            return await self._execute_remember(command.content, user_id=user_id, conversation_id=conversation_id)
        if command.action == "forget":
            return await self._execute_forget(command.target, user_id=user_id)
        if command.action == "clear":
            return await self._execute_clear(user_id=user_id, conversation_id=conversation_id)
        return await self._execute_recall(
            command.recall_kind,
            user_id=user_id,
            message=message,
            history=history,
            short_memory=short_memory,
        )

    async def _execute_remember(self, content: str, *, user_id: str, conversation_id: str) -> str:
        candidates = self._rule_candidates(content)
        explicit = True
        if not candidates:
            candidates = [
                MemoryCandidate(
                    memory_type="explicit",
                    memory_key=_hash_key("explicit", content),
                    content=content,
                )
            ]
        else:
            # 保留用户原始语义，显式记住统一标记 pinned + explicit
            candidates = [replace(item, pinned=True, retention="explicit") for item in candidates]
        stored_texts: list[str] = []
        sensitive_any = False
        for candidate in candidates:
            stored = await self._persist_candidate(
                user_id,
                replace(candidate, pinned=explicit, retention="explicit"),
                conversation_id=conversation_id,
                source_turn="explicit",
            )
            if stored is None:
                continue
            stored_texts.append(stored.content)
            sensitive_any = sensitive_any or stored.sensitive
        await self._maintenance(user_id)
        if not stored_texts:
            return "抱歉呀，这条内容我没能记住，请稍后再试一次～"
        joined = "；".join(stored_texts)
        if sensitive_any:
            return f"好的，我记住啦（敏感内容已加密保存）：{joined} 😊 之后的会话里我也会记得～"
        return f"好的，我记住啦：{joined} 😊 之后的会话里我也会记得～"

    async def _execute_forget(self, target: str, *, user_id: str) -> str:
        memories = await self.active_memories(user_id)
        keywords = [token for token in _tokens(target) if token not in TOKEN_STOPWORDS]
        target_clean = _strip_particles(target)
        matched: list[LongMemory] = []
        for memory in memories:
            haystack = f"{memory.memory_key} {memory.memory_type} {memory.content}"
            if target_clean and target_clean in haystack:
                matched.append(memory)
            elif keywords and any(keyword in haystack for keyword in keywords):
                matched.append(memory)
        if not matched:
            return f"我这边没有找到关于「{target_clean or target}」的记忆，所以不需要删除哦～"
        await asyncio.to_thread(self._store.soft_delete_long, user_id, [item.memory_id for item in matched])
        return f"好的，我已经忘掉关于「{target_clean or target}」的记忆啦～ 之后不会再提起它 😊"

    async def _execute_clear(self, *, user_id: str, conversation_id: str) -> str:
        try:
            await asyncio.to_thread(self._store.clear_long, user_id)
            await asyncio.to_thread(self._store.clear_short_user, user_id)
            if conversation_id:
                await asyncio.to_thread(self._store.delete_short, conversation_id, user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("clear memory failed userId=%s: %s", user_id, exc)
            return "抱歉呀，清除记忆暂时没有成功，请稍后再试一次～"
        return "好的，我已经清除了你的长期记忆和当前会话摘要，之后不会再召回这些内容啦～ 😊"

    async def _execute_recall(
        self,
        kind: str,
        *,
        user_id: str,
        message: str,
        history: list[dict[str, str]],
        short_memory: ShortMemory | None,
    ) -> str:
        previous_user = [
            " ".join((turn.get("content") or "").split())
            for turn in history
            if turn.get("role") == "user" and (turn.get("content") or "").strip()
        ]
        if kind == "name":
            memories = await self.active_memories(user_id)
            nickname = next((item for item in memories if item.memory_type == "nickname"), None)
            name = self._extract_name(nickname.content if nickname else "")
            if nickname and name:
                return f"我记得你在之前的会话里告诉过我，你叫{name}呀～"
            history_name = self._name_from_history(previous_user)
            if history_name:
                return f"你在这个会话里告诉过我，你叫{history_name}呀～ 😊"
            if not previous_user and not short_memory:
                return "抱歉，我这边没有关于你名字的记忆，不记得你叫什么哦～ 可以再告诉我一次吗？😊"
            return "我这边还没有关于你名字的记忆，不记得你叫什么哦～ 可以再告诉我一次，我会在之后的会话里记住 😊"
        if kind == "preference":
            memories = _drop_conflicting_preferences(await self.active_memories(user_id))
            ordered = sorted(
                memories,
                key=lambda item: (item.updated_at or item.created_at or self._now()),
                reverse=True,
            )
            prefs = [
                item
                for item in ordered
                if item.memory_type == "preference" and item.content.startswith("我喜欢")
            ]
            if not prefs:
                prefs = [
                    item
                    for item in ordered
                    if item.memory_type == "preference"
                    and "喜欢" in item.content
                    and not item.content.startswith("我不喜欢")
                ]
            dislikes = [
                item
                for item in ordered
                if item.memory_type == "preference" and item.content.startswith("我不喜欢")
            ]
            if prefs:
                listing = "；".join(item.content for item in prefs[:5])
                reply = f"我记得你之前告诉过我：{listing}～"
                if dislikes:
                    dislike_text = "；".join(item.content for item in dislikes[:3])
                    reply += f"；另外，{dislike_text}～"
                return reply
            if dislikes:
                dislike_text = "；".join(item.content for item in dislikes[:3])
                return f"我记得你：{dislike_text}～"
            return "抱歉，我这边没有关于你偏好的记忆，不记得你喜欢什么哦～ 你可以告诉我，我会在之后的会话里记住 😊"
        if kind == "previous":
            summary_questions = self._summary_user_lines(short_memory)
            if summary_questions:
                if len(summary_questions) > 5:
                    shown = [*summary_questions[:2], "…", *summary_questions[-3:]]
                else:
                    shown = summary_questions
                listing = "；".join(f"{idx}. {text[:40]}" for idx, text in enumerate(shown, start=1))
                return f"根据本会话的短期摘要，你之前问过：{listing}"
            if not previous_user:
                return (
                    "这是我们当前会话的第一条消息，我这边还没有你之前的提问记录哦～ "
                    "你可以直接告诉我你现在想问什么 😊"
                )
            shown_questions = previous_user[-3:]
            listing = "；".join(f"{idx}. {text[:40]}" for idx, text in enumerate(shown_questions, start=1))
            prefix = "我目前只记得本会话最近几轮的对话，" if len(history) >= 20 else "在这个会话里，"
            return f"{prefix}你之前问过：{listing}"
        memories = await self.active_memories(user_id)
        if not memories:
            return (
                "抱歉，我这边还没有关于你的长期记忆，不记得你之前告诉过我什么哦～ "
                "你可以告诉我你的称呼或偏好，我会记下来 😊"
            )
        listing = "；".join(item.content for item in memories[:3])
        return f"我记得关于你的这些信息：{listing}～"

    @staticmethod
    def _extract_name(content: str) -> str:
        match = RECALLED_NAME_RE.search(content or "")
        if match:
            name = match.group(1).strip()
            if name and name not in NAME_STOPWORDS:
                return name
        text = (content or "").strip()
        return text[:12] if text and text not in NAME_STOPWORDS else ""

    @staticmethod
    def _name_from_history(previous_user: list[str]) -> str | None:
        name = None
        for text in previous_user:
            matches = RECALLED_NAME_RE.findall(text)
            for candidate in matches:
                if candidate and candidate not in NAME_STOPWORDS:
                    name = candidate
        return name

    @staticmethod
    def _summary_user_lines(short_memory: ShortMemory | None) -> list[str]:
        if short_memory is None or not short_memory.summary.strip():
            return []
        lines: list[str] = []
        for line in short_memory.summary.splitlines():
            text = line.strip()
            if text.startswith("早期摘要："):
                for item in text.removeprefix("早期摘要：").split("；"):
                    snippet = item.strip()
                    if snippet:
                        lines.append(snippet)
            elif text.startswith("用户："):
                content = text.removeprefix("用户：").split("｜")[0].strip()
                if content:
                    lines.append(content)
        return lines

    # ---------- 重要信息抽取（规则 + 可选 LLM） ----------
    def _preference_candidates_from_value(
        self, value: str, *, negative: bool, confidence: float
    ) -> list[MemoryCandidate]:
        cleaned = PREFERENCE_REQUEST_TAIL_RE.sub("", _strip_particles(value)).strip()
        cleaned = _strip_particles(cleaned)
        if (
            not cleaned
            or cleaned in PREFERENCE_VALUE_STOPWORDS
            or QUERY_VALUE_RE.match(cleaned)
            or "什么" in cleaned
            or "哪" in cleaned
            or cleaned.endswith(("吗", "呢"))
        ):
            return []
        results: list[MemoryCandidate] = []
        for part in re.split(r"(?:以及|还有|和|、|/|也喜欢|也偏爱|也爱)", cleaned):
            item = _strip_particles(part)
            if (
                not item
                or item in PREFERENCE_VALUE_STOPWORDS
                or QUERY_VALUE_RE.match(item)
                or "什么" in item
                or "哪" in item
            ):
                continue
            prefix_key = "dislike" if negative else "preference"
            content = f"我不喜欢{item}" if negative else f"我喜欢{item}"
            results.append(
                MemoryCandidate(
                    memory_type="preference",
                    memory_key=f"{prefix_key}:{_topic_token(item)}"[:128],
                    content=content,
                    confidence=confidence,
                )
            )
        return results

    def _preference_candidates_from_text(self, text: str, confidence: float) -> list[MemoryCandidate]:
        """按分句解析偏好表达，支持省略主语、否定与并列续接（如“喜欢英语不喜欢数学，喜欢长跑和户外活动”）。"""
        results: list[MemoryCandidate] = []
        last_positive = False
        for clause in CLAUSE_SPLIT_RE.split(text or ""):
            clause = clause.strip()
            if not clause:
                continue
            matches = list(PREFERENCE_CLAUSE_RE.finditer(clause))
            if matches:
                last_positive = False
                for match in matches:
                    negative = bool(match.group("neg"))
                    results.extend(
                        self._preference_candidates_from_value(
                            match.group("value"), negative=negative, confidence=confidence
                        )
                    )
                    last_positive = not negative
            elif last_positive and len(clause) <= 15 and PREFERENCE_OBJECT_VERBS_RE.match(clause):
                results.extend(
                    self._preference_candidates_from_value(clause, negative=False, confidence=confidence)
                )
                last_positive = False
            else:
                last_positive = False
        return results

    @staticmethod
    def _normalize_nickname_name(content: str) -> str:
        text = _strip_particles(content)
        if not text:
            return ""
        match = NICKNAME_EXTRACT_RE.search(text)
        if match:
            name = match.group(1).strip()
        else:
            cleaned = re.sub(r"^(?:用户|昵称|称呼|名字|叫)+[：:\s]*", "", text).strip()
            name = cleaned if 0 < len(cleaned) <= 12 and re.fullmatch(r"[\u4e00-\u9fa5A-Za-z0-9_]+", cleaned) else ""
        if not name or name in NAME_STOPWORDS or name.endswith(("吗", "呢")):
            return ""
        return name

    def _rule_candidates(self, text: str) -> list[MemoryCandidate]:
        message = (text or "").strip()
        if not message:
            return []
        candidates: list[MemoryCandidate] = []

        if not self._recall_kind(message):
            names: list[str] = []
            for match in NICKNAME_EXTRACT_RE.finditer(message):
                start = match.start()
                if start > 0 and message[start - 1] in "别不莫":
                    continue
                cleaned = match.group(1).strip()
                if cleaned and cleaned not in NAME_STOPWORDS and not cleaned.endswith(("吗", "呢")):
                    names.append(cleaned)
            if names:
                # 同一句出现多个称呼时以最后一次更正为准（“我叫小明，我现在叫小美” → 小美）
                candidates.append(
                    MemoryCandidate(
                        memory_type="nickname",
                        memory_key="nickname",
                        content=f"我叫{names[-1]}",
                        confidence=0.95,
                    )
                )

        candidates.extend(self._preference_candidates_from_text(message, 0.9))

        for match in EVENT_EXTRACT_RE.finditer(message):
            value = _strip_particles(match.group(1))
            if not value or QUERY_VALUE_RE.match(value) or "什么" in value or "哪" in value or "吗" in value:
                continue
            now = self._now()
            candidates.append(
                MemoryCandidate(
                    memory_type="event",
                    memory_key=_hash_key("event", value),
                    content=f"我买了{value}",
                    confidence=0.82,
                    valid_from=now,
                    valid_until=now + timedelta(days=30),
                )
            )

        return self._dedupe_candidates(candidates)

    @staticmethod
    def _dedupe_candidates(candidates: list[MemoryCandidate]) -> list[MemoryCandidate]:
        merged: dict[str, MemoryCandidate] = {}
        for candidate in candidates:
            existing = merged.get(candidate.memory_key)
            if existing is None or candidate.confidence > existing.confidence:
                merged[candidate.memory_key] = candidate
        return list(merged.values())

    async def _llm_candidates(self, user_message: str, assistant_answer: str) -> list[MemoryCandidate]:
        if self._llm is None or not self._settings.memory_llm_extract_enabled:
            return []
        raw = ""
        try:
            messages = build_memory_extract_messages(user_message, assistant_answer)
            async for delta in self._llm.stream_chat(messages, temperature=0.0, max_tokens=300):
                raw += delta
        except Exception as exc:  # noqa: BLE001 - LLM 抽取失败不影响回答与规则抽取
            logger.debug("memory llm extract failed: %s", exc)
            return []
        data = _parse_json_object(raw)
        if not data:
            return []
        items = data.get("memories")
        if not isinstance(items, list):
            return []
        now = self._now()
        min_confidence = float(self._settings.memory_min_confidence)
        candidates: list[MemoryCandidate] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                confidence = float(item.get("confidence", 0.0))
            except (TypeError, ValueError):
                continue
            if confidence < min_confidence:
                continue
            content = str(item.get("content") or "").strip()
            if not content or len(content) > 120:
                continue
            confidence = min(confidence, 1.0)
            memory_type = str(item.get("type") or "fact").strip().lower()
            if memory_type not in ("nickname", "preference", "fact", "event", "explicit"):
                memory_type = "fact"
            if memory_type == "nickname":
                name = self._normalize_nickname_name(content)
                if not name:
                    continue
                candidates.append(
                    MemoryCandidate(
                        memory_type="nickname",
                        memory_key="nickname",
                        content=f"我叫{name}",
                        confidence=confidence,
                    )
                )
                continue
            # 模型可能把“不喜欢英语”存成 fact；含偏好动词时统一归入 preference 并复用同一套主题键
            if memory_type in ("fact", "event", "explicit") and re.search(
                r"(?:喜欢|偏好|偏爱|爱用|常用|习惯用|讨厌)", content
            ):
                memory_type = "preference"
            if memory_type == "preference":
                parsed = self._preference_candidates_from_text(content, confidence)
                if not parsed:
                    negative = bool(re.match(r"^(?:用户|我)?(?:不|不太|不怎么)", content))
                    value = re.sub(
                        r"^(?:用户|我)?(?:不太|不怎么|不)?(?:比较|很|最|更|特别|平时|一般)?"
                        r"(?:喜欢|偏好|偏爱|爱用|常用|习惯用)?",
                        "",
                        content,
                    ).strip()
                    for part in re.split(r"[，,、；;]|以及|还有", value):
                        parsed.extend(
                            self._preference_candidates_from_value(
                                part, negative=negative, confidence=confidence
                            )
                        )
                candidates.extend(parsed)
                continue
            content = _strip_particles(content)
            if not content:
                continue
            valid_until = None
            if memory_type == "event":
                try:
                    days = int(item.get("validDays") or 30)
                except (TypeError, ValueError):
                    days = 30
                valid_until = now + timedelta(days=max(1, min(days, 365)))
            candidates.append(
                MemoryCandidate(
                    memory_type=memory_type,
                    memory_key=_hash_key(memory_type, content)[:128],
                    content=content,
                    confidence=confidence,
                    valid_from=now if memory_type == "event" else None,
                    valid_until=valid_until,
                )
            )
        return self._dedupe_candidates(candidates)

    async def _persist_candidate(
        self,
        user_id: str,
        candidate: MemoryCandidate,
        *,
        conversation_id: str,
        source_turn: str,
        request_id: str = "",
    ) -> LongMemory | None:
        if not user_id or not candidate.content.strip():
            return None
        minimized, sensitive = _minimize_sensitive(candidate.content)
        if not minimized.strip():
            return None
        now = self._now()
        embedding = await self._embed_one(minimized)
        content_enc = None
        if sensitive:
            if self._cipher is None:
                logger.warning("memory cipher unavailable, skip sensitive memory")
                return None
            content_enc = self._cipher.encrypt(minimized)
        stored_content = "" if sensitive else minimized
        ttl = timedelta(days=self._settings.memory_long_ttl_days)

        existing_rows = await asyncio.to_thread(self._list_long_safe, user_id)
        # 同一主题的喜欢/不喜欢互斥：更新为新偏好时软删旧对立偏好
        # （同 key 或主题重叠，如 不喜欢打游戏 → 喜欢打游戏/游戏相关商品）
        opposite_conflicts: list[LongMemory] = []
        new_core = ""
        if candidate.memory_type == "preference":
            key_prefix, _, key_token = candidate.memory_key.partition(":")
            if key_prefix in ("preference", "dislike") and key_token:
                new_core = _preference_core(minimized)
                opposite_prefix = "dislike:" if key_prefix == "preference" else "preference:"
                opposite_key = f"{opposite_prefix}{key_token}"
                for row in existing_rows:
                    if not self._is_active(row, now):
                        continue
                    if not (row.memory_key or "").startswith(opposite_prefix):
                        continue
                    row_core = _preference_core(row.content)
                    if row.memory_key == opposite_key or (
                        new_core and row_core and _preference_topics_overlap(new_core, row_core)
                    ):
                        opposite_conflicts.append(row)
        existing = next(
            (row for row in existing_rows if row.memory_key == candidate.memory_key and self._is_active(row, now)),
            None,
        )
        # 同向偏好主题重叠（如“喜欢户外运动”与“喜欢户外活动”）时复用旧记忆，避免重复与推荐偏离
        if existing is None and candidate.memory_type == "preference" and new_core:
            same_prefix = "dislike:" if candidate.memory_key.startswith("dislike:") else "preference:"
            for row in existing_rows:
                if not self._is_active(row, now) or not (row.memory_key or "").startswith(same_prefix):
                    continue
                row_core = _preference_core(row.content)
                if row_core and row_core == new_core:
                    if row.content == minimized:
                        return row
                    existing = row
                    break
        # P7 人物画像/称呼频繁更替降级：24h 窗口内冲突次数决定自动覆盖 / 暂不覆盖 / 标记不可靠
        is_profile = self._is_profile_memory(candidate)
        old_value = (
            existing.content
            if existing is not None
            else (opposite_conflicts[0].content if opposite_conflicts else "")
        )
        # 仅当内容真正变化（同 key 改值 / 反转生成新 key）才算冲突；同内容重复提及只清理历史矛盾脏数据
        has_conflict = bool(
            (existing is not None and existing.content != minimized)
            or (existing is None and opposite_conflicts)
        )
        if is_profile and has_conflict:
            decision = self._profile_conflict_decision(
                user_id, candidate.memory_key, minimized, old_value, now, request_id
            )
            if decision in ("pending", "unstable", "rejected", "skip"):
                logger.info(
                    "profile conflict %s userId=%s key=%s requestId=%s",
                    decision,
                    user_id,
                    candidate.memory_key,
                    request_id,
                )
                return existing
        if opposite_conflicts:
            try:
                await asyncio.to_thread(
                    self._store.soft_delete_long,
                    user_id,
                    [row.memory_id for row in opposite_conflicts],
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("supersede opposite preference failed: %s", exc)
        if existing is not None:
            existing.memory_type = candidate.memory_type
            existing.content = stored_content
            existing.content_enc = content_enc
            existing.sensitive = sensitive
            if embedding is not None:
                existing.embedding = embedding
            existing.confidence = max(float(existing.confidence), float(candidate.confidence))
            existing.pinned = existing.pinned or candidate.pinned
            if candidate.retention == "explicit":
                existing.retention = "explicit"
            existing.valid_from = candidate.valid_from or existing.valid_from
            existing.valid_until = candidate.valid_until or existing.valid_until
            existing.source_conversation_id = conversation_id or existing.source_conversation_id
            existing.source_turn = source_turn or existing.source_turn
            existing.updated_at = now
            existing.expires_at = now + ttl
            try:
                await asyncio.to_thread(self._store.update_long, existing)
            except Exception as exc:  # noqa: BLE001
                logger.warning("update long memory failed: %s", exc)
                return None
            existing.content = minimized
            if is_profile and has_conflict:
                self._record_profile_audit(
                    user_id, candidate.memory_key, "AUTO_UPDATE", old_value, minimized, request_id
                )
            return existing

        new_memory = LongMemory(
            memory_id=uuid.uuid4().hex,
            user_id=user_id,
            memory_type=candidate.memory_type,
            memory_key=candidate.memory_key[:128],
            content=stored_content,
            content_enc=content_enc,
            sensitive=sensitive,
            embedding=embedding,
            confidence=float(candidate.confidence),
            source_conversation_id=conversation_id or None,
            source_turn=source_turn or None,
            valid_from=candidate.valid_from,
            valid_until=candidate.valid_until,
            pinned=candidate.pinned,
            retention=candidate.retention,
            status="ACTIVE",
            created_at=now,
            updated_at=now,
            expires_at=now + ttl,
        )
        try:
            await asyncio.to_thread(self._store.insert_long, new_memory)
        except Exception as exc:  # noqa: BLE001
            logger.warning("insert long memory failed: %s", exc)
            return None
        new_memory.content = minimized
        if is_profile:
            self._record_profile_audit(
                user_id,
                candidate.memory_key,
                "AUTO_UPDATE" if has_conflict else "CREATE",
                old_value,
                minimized,
                request_id,
            )
        return new_memory

    # ---------- P7 人物画像/称呼频繁更替降级 ----------
    @staticmethod
    def _is_profile_memory(candidate: MemoryCandidate) -> bool:
        return (
            candidate.memory_type in ("nickname", "preference")
            or candidate.memory_key == "nickname"
            or candidate.memory_key.startswith(("preference:", "dislike:"))
        )

    @staticmethod
    def _profile_topic(memory_key: str) -> str:
        key = memory_key or ""
        if ":" in key:
            return key.split(":", 1)[1]
        return key

    def _profile_audits_safe(self, user_id: str, now: datetime) -> list[dict[str, Any]]:
        fn = getattr(self._store, "list_profile_audit", None)
        if fn is None:
            return []
        try:
            return fn(user_id, now - PROFILE_AUDIT_WINDOW)
        except Exception as exc:  # noqa: BLE001
            logger.warning("list profile audit failed userId=%s: %s", user_id, exc)
            return []

    def _record_profile_audit(
        self,
        user_id: str,
        memory_key: str,
        action: str,
        before_value: str = "",
        after_value: str = "",
        request_id: str = "",
    ) -> None:
        fn = getattr(self._store, "insert_profile_audit", None)
        if fn is None:
            return
        try:
            fn(user_id, memory_key, action, before_value, after_value, request_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "insert profile audit failed userId=%s key=%s action=%s: %s",
                user_id,
                memory_key,
                action,
                exc,
            )

    def _profile_conflict_decision(
        self,
        user_id: str,
        memory_key: str,
        new_value: str,
        old_value: str,
        now: datetime,
        request_id: str,
    ) -> str:
        """返回 allow / skip / pending / unstable / rejected，并记录非 allow 的审计事件。"""
        audits = self._profile_audits_safe(user_id, now)
        topic = self._profile_topic(memory_key)
        topic_audits = [item for item in audits if self._profile_topic(str(item.get("memory_key") or "")) == topic]
        if any(item.get("action") == "UNSTABLE" for item in topic_audits):
            self._record_profile_audit(user_id, memory_key, "REJECTED", old_value, new_value, request_id)
            return "rejected"
        pending = [item for item in topic_audits if item.get("action") == "CONFLICT_PENDING"]
        if pending:
            if str(pending[-1].get("after_value") or "") == new_value:
                return "skip"
            self._record_profile_audit(user_id, memory_key, "UNSTABLE", old_value, new_value, request_id)
            return "unstable"
        change_count = sum(1 for item in topic_audits if item.get("action") in ("AUTO_UPDATE", "CONFIRMED"))
        if change_count >= 2:
            self._record_profile_audit(user_id, memory_key, "UNSTABLE", old_value, new_value, request_id)
            return "unstable"
        if change_count == 1:
            self._record_profile_audit(user_id, memory_key, "CONFLICT_PENDING", old_value, new_value, request_id)
            return "pending"
        return "allow"

    def _profile_unstable(self, user_id: str) -> bool:
        audits = self._profile_audits_safe(user_id, self._now())
        return any(item.get("action") == "UNSTABLE" for item in audits)

    async def profile_conflict_status(self, user_id: str) -> dict[str, Any]:
        """P7 三层降级-画像层：level 0 正常 / 1 需追问确认（CONFLICT_PENDING）/ 2 已不可靠（UNSTABLE）。"""
        if not self.enabled or not user_id:
            return {"level": 0, "pending": None}
        audits = await asyncio.to_thread(self._profile_audits_safe, user_id, self._now())
        latest_by_topic: dict[str, dict[str, Any]] = {}
        for item in audits:
            topic = self._profile_topic(str(item.get("memory_key") or ""))
            latest_by_topic[topic] = item
        if any(item.get("action") == "UNSTABLE" for item in audits):
            return {"level": 2, "pending": None}
        pending_items = [
            item
            for item in latest_by_topic.values()
            if item.get("action") == "CONFLICT_PENDING"
            and str(item.get("before_value") or "") != str(item.get("after_value") or "")
        ]
        if pending_items:
            item = pending_items[-1]
            return {
                "level": 1,
                "pending": {
                    "memory_key": str(item.get("memory_key") or ""),
                    "before_value": str(item.get("before_value") or ""),
                    "after_value": str(item.get("after_value") or ""),
                    "request_id": str(item.get("request_id") or ""),
                },
            }
        return {"level": 0, "pending": None}

    async def resolve_pending_profile(
        self, user_id: str, *, confirm: bool, conversation_id: str = "", request_id: str = ""
    ) -> str:
        """处理第二层追问确认：用户确认则更新画像并记 CONFIRMED，拒绝则保持原值并记 REJECTED。"""
        status = await self.profile_conflict_status(user_id)
        pending = status.get("pending") if isinstance(status, dict) else None
        if not pending:
            return ""
        key = str(pending.get("memory_key") or "")
        before = str(pending.get("before_value") or "")
        after = str(pending.get("after_value") or "")
        if not key or not after:
            return ""
        if not confirm:
            self._record_profile_audit(user_id, key, "REJECTED", before, after, request_id)
            return "好的，那先保持之前的记录不变～ 如果之后想修改，随时告诉我 😊"
        now = self._now()
        ttl = timedelta(days=self._settings.memory_long_ttl_days)
        memory_type = "nickname" if key == "nickname" else "preference"
        memories = await self.active_memories(user_id)
        existing = next((item for item in memories if item.memory_key == key), None)
        embedding = await self._embed_one(after)
        if existing is not None:
            existing.content = after
            existing.content_enc = None
            existing.sensitive = False
            if embedding is not None:
                existing.embedding = embedding
            existing.updated_at = now
            existing.expires_at = now + ttl
            await asyncio.to_thread(self._store.update_long, existing)
        else:
            await asyncio.to_thread(
                self._store.insert_long,
                LongMemory(
                    memory_id=uuid.uuid4().hex,
                    user_id=user_id,
                    memory_type=memory_type,
                    memory_key=key[:128],
                    content=after,
                    content_enc=None,
                    sensitive=False,
                    embedding=embedding,
                    confidence=0.95,
                    source_conversation_id=conversation_id or None,
                    source_turn=request_id or None,
                    pinned=False,
                    retention="explicit",
                    status="ACTIVE",
                    created_at=now,
                    updated_at=now,
                    expires_at=now + ttl,
                ),
            )
        if _is_preference_key(key):
            new_core = _preference_core(after)
            opposite_prefix = "dislike:" if key.startswith("preference:") else "preference:"
            conflicts = [
                item
                for item in memories
                if (item.memory_key or "").startswith(opposite_prefix)
                and _preference_topics_overlap(new_core, _preference_core(item.content))
            ]
            if conflicts:
                try:
                    await asyncio.to_thread(
                        self._store.soft_delete_long, user_id, [item.memory_id for item in conflicts]
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("resolve pending preference supersede failed: %s", exc)
        self._record_profile_audit(user_id, key, "CONFIRMED", before, after, request_id)
        return f"好的，已按最新信息更新～ 以后我会记住：{after} 😊"

    def _list_long_safe(self, user_id: str) -> list[LongMemory]:
        try:
            return self._store.list_long(user_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("list long memory failed userId=%s: %s", user_id, exc)
            return []

    # ---------- 淘汰维护（TTL / 条数 / 业务有效期；pinned 不参与普通淘汰） ----------
    async def maintenance(self, user_id: str) -> None:
        if not user_id:
            return
        await self._maintenance(user_id)

    async def _maintenance(self, user_id: str) -> None:
        now = self._now()
        rows = await self._list_long(user_id)
        active = [row for row in rows if row.status == "ACTIVE"]
        expired: list[str] = []
        for row in active:
            if row.valid_until is not None and row.valid_until <= now:
                expired.append(row.memory_id)
            elif not row.is_protected() and row.expires_at is not None and row.expires_at <= now:
                expired.append(row.memory_id)
        if expired:
            try:
                await asyncio.to_thread(self._store.soft_delete_long, user_id, expired)
            except Exception as exc:  # noqa: BLE001
                logger.warning("purge expired memory failed userId=%s: %s", user_id, exc)
            active = [row for row in active if row.memory_id not in set(expired)]

        max_items = max(1, int(self._settings.memory_long_max_items))
        while len(active) > max_items:
            removable = [row for row in active if not row.is_protected()]
            if not removable:
                break
            removable.sort(key=lambda row: (row.updated_at or row.created_at or now, row.memory_id))
            victim = removable[0]
            try:
                await asyncio.to_thread(self._store.soft_delete_long, user_id, [victim.memory_id])
            except Exception as exc:  # noqa: BLE001
                logger.warning("evict memory failed userId=%s: %s", user_id, exc)
                break
            active = [row for row in active if row.memory_id != victim.memory_id]

    # ---------- 回答后异步写入（短期摘要/槽位 + 长期重要信息） ----------
    async def after_turn(
        self,
        *,
        user_id: str,
        conversation_id: str,
        request_id: str,
        user_message: str,
        assistant_answer: str,
        intent: dict[str, Any] | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        finish_reason: str = "completed",
        command_handled: bool = False,
    ) -> None:
        if not self.enabled or not user_id or not conversation_id:
            return
        if not self._settings.memory_write_enabled:
            return
        try:
            await self._update_short(
                user_id=user_id,
                conversation_id=conversation_id,
                request_id=request_id,
                user_message=user_message,
                assistant_answer=assistant_answer,
                intent=intent or {},
                tool_calls=tool_calls or [],
                finish_reason=finish_reason,
            )
            if not command_handled and finish_reason in ("completed", "refused"):
                rule_candidates = self._rule_candidates(user_message)
                llm_candidates = await self._llm_candidates(user_message, assistant_answer)
                merged: dict[str, MemoryCandidate] = {item.memory_key: item for item in rule_candidates}
                for item in llm_candidates:
                    existing = merged.get(item.memory_key)
                    if existing is None or item.confidence > existing.confidence:
                        merged[item.memory_key] = item
                min_confidence = float(self._settings.memory_min_confidence)
                for candidate in merged.values():
                    if candidate.confidence < min_confidence:
                        continue
                    await self._persist_candidate(
                        user_id,
                        candidate,
                        conversation_id=conversation_id,
                        source_turn=request_id,
                        request_id=request_id,
                    )
            await self._maintenance(user_id)
        except Exception as exc:  # noqa: BLE001 - 异步写入失败不影响当轮回答
            logger.warning(
                "memory after_turn failed requestId=%s conversationId=%s: %s",
                request_id,
                conversation_id,
                exc,
            )

    async def _update_short(
        self,
        *,
        user_id: str,
        conversation_id: str,
        request_id: str,
        user_message: str,
        assistant_answer: str,
        intent: dict[str, Any],
        tool_calls: list[dict[str, Any]],
        finish_reason: str,
    ) -> None:
        if finish_reason == "error" or not (user_message or "").strip():
            return
        now = self._now()
        existing = await self.load_short(conversation_id, user_id)
        max_chars = max(200, int(self._settings.memory_summary_max_chars))
        early = ""
        summary_lines: list[str] = []
        if existing is not None and existing.summary.strip():
            for raw_line in existing.summary.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                if line.startswith("早期摘要："):
                    early = line.removeprefix("早期摘要：").strip()
                else:
                    summary_lines.append(line)
        user_part = _condense(user_message, 50)
        answer_part = _condense(assistant_answer, 40) if (assistant_answer or "").strip() else "（无回复内容）"
        new_line = f"用户：{user_part}｜客服：{answer_part}"
        if not summary_lines or summary_lines[-1] != new_line:
            summary_lines.append(new_line)

        def total_chars() -> int:
            prefix = len("早期摘要：") + len(early) + 1 if early else 0
            return prefix + sum(len(line) + 1 for line in summary_lines)

        # 超出 20 轮/预算时，把最早轮次的用户问题折叠进「早期摘要」，保留早期信息而非直接丢弃
        while len(summary_lines) > 1 and (total_chars() > max_chars or len(summary_lines) > 40):
            popped = summary_lines.pop(0)
            popped_user = popped.removeprefix("用户：").split("｜")[0].strip()
            if popped_user:
                if not early:
                    early = popped_user
                elif popped_user not in early:
                    early = f"{early}；{popped_user}"
                if len(early) > 240:
                    early = early[:240]
        if early:
            detail_chars = sum(len(line) + 1 for line in summary_lines)
            available = max(20, max_chars - detail_chars - len("早期摘要："))
            early = early[:available].rstrip("；")
        summary_parts: list[str] = []
        if early:
            summary_parts.append(f"早期摘要：{early}")
        summary_parts.extend(summary_lines)
        summary = "\n".join(summary_parts)

        slots: dict[str, Any] = dict(existing.slots or {}) if existing else {}
        intent_slots = intent.get("slots") if isinstance(intent.get("slots"), dict) else {}
        for key, value in intent_slots.items():
            if value not in (None, ""):
                slots[key] = value

        previous_tool_lines = []
        if existing and existing.tool_summary.strip():
            previous_tool_lines = [line for line in existing.tool_summary.splitlines() if line.strip()]
        current_tools = "；".join(
            f"{str(call.get('toolName') or 'tool')}:{str(call.get('resultSummary') or '')}"
            for call in tool_calls[-3:]
            if isinstance(call, dict)
        )
        if current_tools:
            previous_tool_lines.append(current_tools)
            previous_tool_lines = previous_tool_lines[-3:]
        tool_summary = "\n".join(previous_tool_lines)[:300]

        task_state = dict(existing.task_state or {}) if existing else {}
        route = str(intent.get("route") or "chitchat")
        task_state.update(
            {
                "lastRoute": route,
                "lastFinishReason": finish_reason,
                "lastRequestId": request_id,
            }
        )
        # P7 意图降级链：澄清同一话题最多 1 次；连续 degraded 次数用于触发转人工
        if route == "clarify":
            task_state["clarifyPending"] = True
            try:
                previous = int(task_state.get("clarifyCount") or 0)
            except (TypeError, ValueError):
                previous = 0
            task_state["clarifyCount"] = previous + 1
        else:
            task_state["clarifyPending"] = False
            task_state["clarifyCount"] = 0
        # 同一问题反复提问检测：保留最近 6 条用户问题签名与语义路由，供三层降级判断
        recent_raw = task_state.get("recentQuestions")
        recent_list = [item for item in recent_raw if isinstance(item, dict)] if isinstance(recent_raw, list) else []
        signature = _question_signature(user_message)
        if signature:
            semantic_route = str(intent.get("clarifyForRoute") or route)
            recent_list.append(
                {"sig": signature, "route": semantic_route, "topic": _repeat_topic(user_message)}
            )
            recent_list = recent_list[-6:]
        task_state["recentQuestions"] = recent_list
        if finish_reason == "degraded":
            try:
                failures = int(task_state.get("consecutiveFailures") or 0)
            except (TypeError, ValueError):
                failures = 0
            task_state["consecutiveFailures"] = failures + 1
        else:
            task_state["consecutiveFailures"] = 0
        short = ShortMemory(
            conversation_id=conversation_id,
            user_id=user_id,
            summary=summary,
            slots=slots,
            task_state=task_state,
            tool_summary=tool_summary,
            turn_count=(existing.turn_count if existing else 0) + 1,
            last_turn_at=now,
            expires_at=now + timedelta(days=self._settings.memory_short_ttl_days),
            created_at=existing.created_at if existing and existing.created_at else now,
            updated_at=now,
        )
        try:
            await asyncio.to_thread(self._store.upsert_short, short)
        except Exception as exc:  # noqa: BLE001
            logger.warning("upsert short memory failed conversationId=%s: %s", conversation_id, exc)


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None
