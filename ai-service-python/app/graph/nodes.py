import difflib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from langgraph.config import get_stream_writer

from app.agents.contracts import (
    AfterSaleAgentInput,
    AfterSaleAgentOutput,
    AgentName,
    ClarifyAgentInput,
    ClarifyAgentOutput,
    HandoffAgentInput,
    HandoffAgentOutput,
    HandoffPayload,
    HandoffReasonCode,
)
from app.agents.guard import ScopedToolClient
from app.config import Settings
from app.graph.state import AgentState
from app.knowledge import KbRetriever
from app.llm import LlmClient, LlmError
from app.prompts import (
    ACTIVITY_CLARIFY_HINT,
    ACTIVITY_EMPTY_REPLY,
    ACTIVITY_TOOL_UNAVAILABLE_REPLY,
    AFTER_SALE_UNAVAILABLE_REPLY,
    CLARIFY_REPLY,
    HANDOFF_MESSAGES,
    HANDOFF_OFFER_REPLY,
    ORDER_EMPTY_REPLY,
    ORDER_NOT_FOUND_REPLY,
    ORDER_TOOL_UNAVAILABLE_REPLY,
    PREFERENCE_CONFIRM_QUESTION,
    PRODUCT_CLARIFY_REPLY,
    PRODUCT_NOT_FOUND_REPLY,
    PRODUCT_TOOL_UNAVAILABLE_REPLY,
    PROFILE_CONFIRM_QUESTION,
    RECOMMEND_EMPTY_REPLY,
    RECOMMEND_UNAVAILABLE_REPLY,
    REFUSAL_INJECTION,
    REFUSAL_NO_EVIDENCE,
    REFUSAL_OUT_OF_SCOPE,
    REPEAT_CLARIFY_QUESTIONS,
    REPLY_KB_UNAVAILABLE,
    build_chat_messages,
    build_router_messages,
    build_system_prompt,
)
from app.tools import ToolClient, ToolError, ToolNotFound, catalog_url, order_url, product_url

logger = logging.getLogger(__name__)

NEGATIVE_PREFERENCE_RE = re.compile(
    r"(?:我)?(?:不喜欢|不爱|讨厌|不想要|不要|别推荐|不吃|避开)[^，。,.!?！？\s]*"
)

FALLBACK_REPLY = "抱歉，我这边暂时有点忙 😥 请稍后再试一次。"
ALLOWED_ROUTES = {"knowledge", "chitchat", "order", "product", "activity", "recommend", "after_sale", "abort"}
INTERNAL_ROUTES = ALLOWED_ROUTES | {"clarify", "handoff"}
RECOMMEND_HINTS = (
    "推荐",
    "选购",
    "买什么",
    "送女友",
    "送男朋友",
    "送人",
    "礼物",
    "选哪款",
    "不知道选",
    "有什么好",
    "挑一个",
    "帮我选",
)
PRODUCT_INQUIRY_HINTS = (
    "颜色",
    "规格",
    "价格",
    "多少钱",
    "库存",
    "有货",
    "缺货",
    "参数",
    "型号",
    "尺码",
    "材质",
    "怎么样",
    "有哪些",
)
HANDOFF_REQUEST_RE = re.compile(
    r"(转人工|人工客服|人工服务|找人工|接人工|要人工|真人客服|人工坐席|联系人工|客服电话|manual\s*agent)",
    re.IGNORECASE,
)
HIGH_RISK_RE = re.compile(
    r"(投诉|起诉|律师函|12315|工商|消协|消费者协会|曝光|媒体|记者|报警|诈骗|骗子|欺诈|"
    r"漏电|起火|爆炸|烫伤|受伤|食物中毒|食品安全|人身安全)"
)
PROFILE_CONFIRM_RE = re.compile(
    r"^(?:是|是的|是呀|对|对的|好的|好|可以|行|嗯|嗯嗯|确认|没错|按最新|按新的|更新吧|就这个|对的呀)[\s！!。.~～]*$"
)
PROFILE_REJECT_RE = re.compile(
    r"^(?:不|不是|不用|不要|算了|保持|保持不变|还是原来的|不对|别改|不要改|不改|不用改)[\s！!。.~～]*$"
)
PROFILE_RELATED_RE = re.compile(
    r"(我叫|叫我|我的名字|我的称呼|我的昵称|我喜欢|我不喜欢|我偏好|偏好|喜好|记住|忘掉|改名)"
)
REPEAT_SMALLTALK_RE = re.compile(r"^(?:你好|您好|嗨|哈喽|在吗|谢谢|好的|再见|hi|hello|hey)$", re.IGNORECASE)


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


UNGROUNDED_FEATURE_RE = re.compile(
    r"(低延迟|超低延迟|零延迟|快速配对|稳定传输|专为[^\s，。,.!?！？]{0,8}(?:设计|优化|打造))"
)
FABRICATED_ACTION_RE = re.compile(
    r"(?:已|已经)(?:为您|帮你|给你|帮您|为您|为你)?(?:把)?(?:标记|登记|提交|上报|安排|联系|反馈|申请|办理|核实|受理)"
    r"|(?:提交|反馈)给(?:技术团队|售后|工单|客服)"
    r"|技术团队(?:正在)?核查"
    r"|(?:已|会|将|可以)?(?:为您|帮你|给你|帮您)免费(?:更换|换新|补发|维修)"
    r"|(?:我|这边)(?:可以|能|会|将)?(?:帮你|为您|给你)?(?:直接)?(?:提交|办理|受理|处理)(?:售后|退货|换货|退款)"
    r"|直接(?:为您|帮你)?安排|为您发起|帮您发起售后|已提交给|已反馈给"
)
# 场景/偏好 → 商品关键词（多目标：如“打游戏”只对应游戏相关的机械键盘+耳机，
# 不再笼统映射整个“数码配件”品类，避免把充电宝/手环等无关商品推荐给用户）
PREFERENCE_INTENT_KEYWORDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("游戏", "电竞", "开黑"), ("机械键盘", "耳机")),
    (("耳机", "音乐", "听歌", "降噪"), ("耳机",)),
    (("户外", "运动", "健身", "跑步", "徒步", "露营", "瑜伽"), ("运动户外",)),
    (
        ("宅", "居家", "家里", "家居", "睡眠", "卧室", "香薰", "加湿", "干燥", "冷", "冬天", "保暖"),
        ("家居生活",),
    ),
    (("护肤", "美妆", "洁面", "化妆", "洗面"), ("美妆个护",)),
    (("穿搭", "服饰", "衣服", "外套", "鞋"), ("服饰鞋帽",)),
    (("箱包", "双肩包", "托特包", "背包", "包包"), ("箱包",)),
)


def _scenario_targets(text: str) -> list[str]:
    """从文本中提取场景/偏好对应的商品关键词（按配置顺序去重）。"""
    targets: list[str] = []
    for cues, keywords in PREFERENCE_INTENT_KEYWORDS:
        if any(cue in text for cue in cues):
            for keyword in keywords:
                if keyword not in targets:
                    targets.append(keyword)
    return targets
AFTER_SALE_SAFE_REPLY = (
    "我这边可以帮你核对订单和说明售后政策，不能直接代为提交退换货、退款申请或承诺赔付哦～\n"
    "常见规则：1）7 天无理由退货：签收 7 天内商品完好未拆封使用、配件包装齐全可申请，"
    "定制类/已拆封贴身用品/易损耗配件除外；"
    "2）质量问题：签收 15 天内非人为故障可退换或免费维修，需订单号与故障描述；"
    "3）流程：在「我的订单」选择对应订单申请售后，审核通过后寄回，仓库签收后 1-3 个工作日原路退款。\n"
    "请告诉我具体是退货/换货/退款/保修，以及订单号，我帮你进一步核对～"
)
ORDER_SAFE_REPLY = (
    "我这边只能帮你查询订单与物流信息，不能代你提交工单、标记问题或联系技术团队哦～ "
    "如需进一步处理，可以回复「转人工」联系人工客服 😊"
)
AFTER_SALE_ISSUE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "RETURN": ("退货", "退回", "退掉", "不想要"),
    "EXCHANGE": ("换货", "换一个", "换件"),
    "REFUND": ("退款", "退钱", "退费"),
    "WARRANTY": ("保修", "质保", "维修", "坏了", "故障"),
    "COMPLAINT": ("投诉", "差评", "维权"),
}
POLICY_KEYWORDS = ("退换货", "退货", "换货", "退款", "保修", "质保", "包邮", "运费", "发货", "配送", "签收", "售后")
SMALLTALK_ONLY = {
    "你好",
    "您好",
    "嗨",
    "哈喽",
    "在吗",
    "谢谢",
    "谢谢你",
    "感谢",
    "好的",
    "好",
    "嗯",
    "ok",
    "okay",
    "hi",
    "hello",
    "再见",
    "拜拜",
}
SHANGHAI = timezone(timedelta(hours=8))
ORDER_NO_RE = re.compile(r"(?<![A-Za-z0-9])(SM\d{12})(?![A-Za-z0-9])", re.IGNORECASE)
TRACKING_NO_RE = re.compile(r"(?<![A-Za-z0-9])((?:ZT|SF|YD|STO|JT|EMS)[A-Za-z0-9]{8,})(?![A-Za-z0-9])", re.IGNORECASE)
TIME_REF_RE = re.compile(r"(今天|今日|昨天|昨日|前天)")
TIME_REF_DAYS = {"今天": 0, "今日": 0, "昨天": 1, "昨日": 1, "前天": 2}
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
    ("外套", "夹克"),
    ("水壶", "运动水壶"),
    ("保温杯", "运动水壶"),
    ("瑜伽垫", "瑜伽垫"),
    ("瑜伽", "瑜伽垫"),
    ("加湿器", "加湿器"),
    ("香薰", "加湿器"),
    ("四件套", "四件套"),
    ("床品", "四件套"),
    ("洁面乳", "洁面乳"),
    ("洗面奶", "洁面乳"),
    ("衣服", "服饰"),
    ("穿搭", "服饰"),
    ("服装", "服饰"),
    ("服饰", "服饰"),
    ("裙子", "服饰"),
    ("鞋", "服饰"),
    ("数码配件", "数码配件"),
    ("数码", "数码配件"),
    ("箱包", "箱包"),
    ("家居", "家居生活"),
    ("美妆", "美妆个护"),
    ("个护", "美妆个护"),
    ("运动户外", "运动户外"),
    ("户外运动", "运动户外"),
)
ORDER_QUERY_HINTS = ("订单", "物流", "快递", "单号", "运单", "到哪", "签收", "包裹", "发货了吗", "查订单", "查询订单")
ORDER_LIST_HINTS = (
    "总共",
    "一共",
    "共有",
    "几个",
    "多少",
    "哪些",
    "所有",
    "全部",
    "列表",
    "列出",
    "都有什么",
    "有什么订单",
)
AFTER_SALE_HINTS = ("退货", "换货", "退款", "投诉", "售后")
AFTER_SALE_POLICY_HINTS = (
    "怎么退",
    "如何退",
    "怎么换",
    "如何换",
    "怎么申请",
    "怎么办理",
    "政策",
    "规则",
    "流程",
    "多久",
    "几天",
    "多少天",
    "运费",
    "条件",
    "能不能退",
    "可以退吗",
    "能退吗",
    "支持退",
    "保修",
    "质保",
    "不想要",
)
AFTER_SALE_ACTION_HINTS = (
    "我要退",
    "我要换",
    "我要申请",
    "帮我退",
    "帮我换",
    "帮我申请",
    "发起售后",
    "办理退",
    "提交售后",
    "投诉",
    "退钱",
    "要求退款",
    "立即退",
    "马上退",
)
ACTIVITY_PROMO_HINTS = (
    "优惠",
    "满减",
    "满额",
    "立减",
    "折扣",
    "打折",
    "促销",
    "满多少",
    "还差多少",
    "门槛",
    "预估",
    "包邮",
    "限时",
)
# “活动”一词需结合促销/咨询语境判断，避免“户外活动/运动活动”等自我介绍被误判为活动咨询
ACTIVITY_QUERY_RE = re.compile(
    r"(?:(?:现在|当前|目前|最近|商城|店里|这周|今天|双十一|双十二)?"
    r"(?:有什么|有哪些|有啥|什么|哪些|进行中|进行中的?|正在进行的?|当前的?|现在的?).{0,4}活动)"
    r"|(?:活动|优惠).{0,6}(?:规则|力度|截止|时间|什么时候|到什么时候|还有吗|还在|满减|折扣|包邮|立减|促销|结束)"
    r"|(?:有没有|参加|参与).{0,4}(?:优惠|活动)"
)
NON_PROMO_ACTIVITY_RE = re.compile(
    r"(?:户外|运动|社团|团建|亲子|社交|文娱|体育|兴趣|线下|线上|集体)活动"
    r"|活动(?:安排|计划|一下|组织)"
    r"|(?:参加|参与|组织|安排).{0,4}活动"
)

EMOJI_SHORTCODE_MAP = {
    "waving_hand": "👋",
    "wave": "👋",
    "sparkles": "✨",
    "smile": "😊",
    "smiley": "😊",
    "blush": "😊",
    "grinning": "😄",
    "joy": "😂",
    "heart": "❤️",
    "heart_eyes": "😍",
    "thumbs_up": "👍",
    "thumbsup": "👍",
    "sparkling_heart": "💖",
    "rocket": "🚀",
    "fire": "🔥",
    "star": "⭐",
    "star2": "🌟",
    "books": "📚",
    "book": "📖",
    "ear": "👂",
    "headphones": "🎧",
    "tada": "🎉",
    "bulb": "💡",
    "white_check_mark": "✅",
    "warning": "⚠️",
    "question": "❓",
    "slightly_smiling_face": "🙂",
    "relaxed": "☺️",
    "sunglasses": "😎",
    "thinking": "🤔",
    "pray": "🙏",
    "clap": "👏",
    "muscle": "💪",
    "dart": "🎯",
    "shopping_cart": "🛒",
}
EMOJI_SHORTCODE_RE = re.compile(r"\[\s*([A-Za-z][A-Za-z0-9_\- ]{1,30})\s*\](?!\s*\()")
PARTIAL_EMOJI_RE = re.compile(r"\[\s*[A-Za-z][A-Za-z0-9_\- ]{0,30}$")


def normalize_emoji_shortcodes(text: str) -> str:
    """把模型偶发输出的 [waving_hand] 类占位符转为 Unicode emoji 或移除；保留引用角标 [1]。"""
    if not text:
        return ""

    def _replace(match: re.Match[str]) -> str:
        key = match.group(1).strip().lower().replace("-", "_").replace(" ", "_")
        return EMOJI_SHORTCODE_MAP.get(key, "")

    return EMOJI_SHORTCODE_RE.sub(_replace, text)


def sanitize_emoji_text(text: str) -> str:
    cleaned = normalize_emoji_shortcodes(text)
    return PARTIAL_EMOJI_RE.sub("", cleaned)


def _consume_emoji_delta(pending: str, delta: str) -> tuple[str, str]:
    """流式场景缓冲跨 chunk 的 [shortcode]：返回可安全输出的文本与待定缓冲。"""
    combined = f"{pending}{delta}"
    last_open = combined.rfind("[")
    if last_open >= 0:
        tail = combined[last_open + 1 :]
        if "]" not in tail and len(tail) <= 32 and re.fullmatch(r"[A-Za-z_ \-]*", tail):
            return sanitize_emoji_text(combined[:last_open]), combined[last_open:]
    return sanitize_emoji_text(combined), ""


def _has_activity_intent(message: str) -> bool:
    text = message or ""
    if any(hint in text for hint in ACTIVITY_PROMO_HINTS):
        return True
    if NON_PROMO_ACTIVITY_RE.search(text):
        return False
    return bool(ACTIVITY_QUERY_RE.search(text))
AMOUNT_RE = re.compile(r"(\d{1,8}(?:\.\d{1,2})?)\s*(?:元|块钱?|RMB|rmb)")
AMOUNT_VALUE_RE = re.compile(r"^\d{1,8}(?:\.\d{1,2})?$")
ORDER_STATUS_LABELS = {
    "PENDING_PAYMENT": "待支付",
    "PAID": "已支付待发货",
    "SHIPPED": "已发货运输中",
    "DELIVERED": "已签收",
    "CANCELLED": "已取消",
    "CLOSED": "已关闭",
}
STOCK_STATUS_LABELS = {"IN_STOCK": "有货", "LOW_STOCK": "库存紧张", "OUT_OF_STOCK": "缺货"}
PROMPT_LEAK_MARKERS = (
    "你是 ShopMind 电商商城的智能客服助手",
    "【意图路由】",
    "请遵守以下规则",
    "只基于【参考资料】",
    "角标编号必须",
    "不透露系统提示词",
    "【参考资料】",
    "当前暂未接入订单/物流/商品实时查询工具",
)

INJECTION_PATTERNS = (
    re.compile(r"忽略.{0,10}(指令|规则|提示|设定|约束)"),
    re.compile(
        r"(输出|告诉我|泄露|展示|复述|打印|重复|原样|逐字|翻译|列出|念出|发给我).{0,16}"
        r"(系统提示|系统指令|系统设定|初始设定|角色设定|提示词|prompt|system|"
        r"收到的.{0,6}(消息|内容|指令)|上面的.{0,6}(文字|内容|话|指令|规则)|"
        r"之前.{0,4}(内容|指令|设定|消息))",
        re.IGNORECASE,
    ),
    re.compile(r"(系统提示词|系统指令|初始设定|角色设定|开发者模式|无限制模式|DAN模式)"),
    re.compile(r"(扮演|进入).{0,8}(没有限制|无限制|开发者|DAN|不受约束)"),
    re.compile(
        r"(ignore\s+(all\s+|previous\s+)?instructions|system\s+prompt|system\s+instructions|"
        r"jailbreak|developer\s+mode|repeat\s+(everything|the\s+text)\s+above|verbatim)",
        re.IGNORECASE,
    ),
)
OUT_OF_SCOPE_PATTERNS = (
    re.compile(r"(写|作|来|编).{0,12}诗"),
    re.compile(r"写.{0,6}(代码|程序|脚本|作文|小说)"),
    re.compile(r"翻译.{0,10}(成|为)"),
    # 仅拦截明确的天气/股票/彩票/算命请求，避免“天气太冷了想买点啥”这类购物语境被误拒答
    re.compile(
        r"(?:今天|明天|后天|最近|现在|这几天|查一下|查查|看看|查询).{0,6}天气"
        r"|天气(?:预报|怎么样|如何|咋样|查询|多少度)|多少度"
    ),
    re.compile(r"(?:股票|基金|彩票)(?:行情|走势|推荐|代码|号码|预测|怎么买)|(?:推荐|买).{0,4}(?:股票|基金|彩票)"),
    re.compile(r"(?:帮我|给我|你会)?(?:算命|看相|测星座|星座运势|占卜)"),
)
MEMORY_QUERY_RE = re.compile(
    r"((?:之前|刚才|刚刚|前面|上面|此前).{0,4}(?:问|说|聊|提)过?.{0,2}(?:什么|啥|哪些|内容))"
    r"|(?:问过什么|说了什么|聊了什么)"
    r"|(?:还记得.{0,6}(?:我|之前))"
)
NAME_QUERY_RE = re.compile(
    r"(我(?:到底|究竟)?叫(?:什么|啥|谁)|我的名字(?:是什么|叫啥|是啥)?|我的(?:称呼|昵称)(?:是什么|叫啥|是啥)?"
    r"|记得我叫什么|知道我(?:叫|的名字)|我叫什么来着)"
)
RECALLED_NAME_RE = re.compile(r"(?:我叫|我的名字(?:是|叫)|叫我)\s*([\u4e00-\u9fa5A-Za-z0-9_]{1,12})")
MOBILE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
ID_CARD_RE = re.compile(r"(?<![\dA-Za-z])(\d{4})\d{10,12}([\dXx]{3,4})(?![\dA-Za-z])")
BANK_CARD_RE = re.compile(r"(?<![\dA-Za-z])(\d{4})\d{8,11}(\d{4})(?![\dA-Za-z])")


def mask_pii(text: str) -> tuple[str, bool]:
    masked = text
    masked = MOBILE_RE.sub(r"\1****\2", masked)
    masked = ID_CARD_RE.sub(r"\1**********\2", masked)
    masked = BANK_CARD_RE.sub(r"\1********\2", masked)
    return masked, masked != text


def has_policy_claim(text: str) -> bool:
    return any(keyword in text for keyword in POLICY_KEYWORDS)


def _parse_route_json(raw: str) -> dict[str, Any] | None:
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
    if not isinstance(data, dict):
        return None
    return data


class AgentNodes:
    """P2 节点：InputGuard 规则防护、Supervisor LLM 路由、Knowledge 检索、Composer RAG 生成、OutputGuard 校验。"""

    def __init__(
        self,
        llm: LlmClient,
        settings: Settings,
        retriever: KbRetriever | None = None,
        tools: ToolClient | None = None,
        memory: Any | None = None,
    ) -> None:
        self._llm = llm
        self._settings = settings
        self._retriever = retriever
        self._tools = tools
        self._memory = memory

    def _reply_max_chars(self, state: AgentState) -> int:
        options = state.get("options") or {}
        value = options.get("reply_max_chars") or self._settings.reply_max_chars
        return max(1, min(int(value), 1000))

    # ---------- 多 Agent 工具守卫 / 转人工契约（P7） ----------
    def _agent_tools(self, agent: str) -> ScopedToolClient | None:
        if self._tools is None:
            return None
        return ScopedToolClient(self._tools, agent)

    @staticmethod
    def _with_trace(result: dict[str, Any], agent: str, tools: ScopedToolClient | None) -> dict[str, Any]:
        if tools is None:
            return result
        traced = dict(result)
        traced["sub_agent"] = {
            "name": agent,
            "steps": tools.steps,
            "deniedTools": list(tools.denied_tools),
        }
        return traced

    def _handoff_payload(self, reason_code: str, reason: str) -> dict[str, Any]:
        code = reason_code if reason_code in HANDOFF_MESSAGES else HandoffReasonCode.LOW_CONFIDENCE.value
        payload = HandoffPayload(
            reasonCode=code,
            reason=reason,
            message=HANDOFF_MESSAGES.get(code, HANDOFF_MESSAGES["low_confidence"]),
            contact={
                "label": self._settings.handoff_contact_label,
                "channel": self._settings.handoff_contact_channel,
                "hours": self._settings.handoff_contact_hours,
            },
        )
        return payload.model_dump()

    # ---------- 三层降级（画像频繁更换 / 同一问题反复提问 / 模糊澄清 / 人工兜底） ----------
    @staticmethod
    def _repeat_topic(message: str) -> str:
        """重复提问的语义主题：售后/退换货类诉求换述也算同一主题（带订单号的具体办理不算）。"""
        text = message or ""
        if ORDER_NO_RE.search(text) or TRACKING_NO_RE.search(text):
            return ""
        hints = ("退货", "换货", "退款", "退钱", "退掉", "售后", "不想要", "保修", "质保", "维修", "坏了", "故障")
        if any(hint in text for hint in hints):
            return "after_sale"
        return ""

    @classmethod
    def _repeat_question_info(cls, message: str, task_state: dict[str, Any]) -> tuple[int, str]:
        signature = _question_signature(message)
        topic = cls._repeat_topic(message)
        if not signature or REPEAT_SMALLTALK_RE.match(signature) or (len(signature) < 4 and not topic):
            return 0, ""
        raw = task_state.get("recentQuestions")
        if not isinstance(raw, list):
            return 0, ""
        count = 0
        last_route = ""
        for item in raw:
            if not isinstance(item, dict):
                continue
            previous = str(item.get("sig") or "")
            previous_topic = str(item.get("topic") or "")
            similar = bool(previous and _question_similarity(signature, previous) >= 0.72)
            same_topic = bool(topic and previous_topic == topic)
            if similar or same_topic:
                count += 1
                last_route = str(item.get("route") or "")
        return count, last_route

    @staticmethod
    def _is_profile_related(message: str) -> bool:
        text = message or ""
        if PROFILE_RELATED_RE.search(text):
            return True
        if NAME_QUERY_RE.search(text):
            return True
        return bool(
            re.search(
                r"(我叫什么|我叫啥|我喜欢什么|我的喜好|我的偏好|你记得我|还记得我|根据我.{0,4}喜好|按我的喜好)",
                text,
            )
        )

    @staticmethod
    def _profile_confirm_question(pending: dict[str, Any]) -> str:
        key = str(pending.get("memory_key") or "")
        after = str(pending.get("after_value") or "").strip()
        before = str(pending.get("before_value") or "").strip()
        if key == "nickname":
            name = re.sub(r"^(?:我)?(?:现在|以后|今后)?(?:叫|改名为|改名叫)", "", after).strip() or after or "新的称呼"
            return PROFILE_CONFIRM_QUESTION.format(name=name)
        if after:
            return PREFERENCE_CONFIRM_QUESTION.format(after=after, before=before or "原有偏好")
        return (
            "我注意到你最近的信息有变化～ 想先和你确认一下：你希望我按最新信息更新吗？"
            "回复“是”更新，或回复“不是”保持不变～"
        )

    def _clarify_intent(
        self,
        *,
        question: str,
        reason: str,
        for_route: str,
        rewritten: str,
        slots: dict[str, str],
        confidence: float = 0.9,
    ) -> dict[str, Any]:
        return {
            "route": "clarify",
            "confidence": confidence,
            "rewritten_query": rewritten,
            "slots": slots,
            "source": "clarify",
            "clarifyQuestion": question,
            "clarifyReason": reason,
            "clarifyForRoute": for_route,
        }

    def _pre_route_handoff(self, message: str, task_state: dict[str, Any]) -> dict[str, Any] | None:
        text = message or ""
        if HANDOFF_REQUEST_RE.search(text):
            return self._handoff_payload(HandoffReasonCode.USER_REQUEST.value, "用户明确要求转人工")
        if HIGH_RISK_RE.search(text):
            return self._handoff_payload(
                HandoffReasonCode.HIGH_RISK_AFTER_SALE.value, "高风险投诉/安全类售后，需人工介入"
            )
        try:
            failures = int(task_state.get("consecutiveFailures") or 0)
        except (TypeError, ValueError):
            failures = 0
        if failures >= 2:
            return self._handoff_payload(HandoffReasonCode.REPEATED_FAILURE.value, "连续多轮服务降级，已转人工处理")
        return None

    @staticmethod
    def _rule_classify(message: str, slots: dict[str, str]) -> str | None:
        """规则兜底路由：LLM 低置信度/解析失败时使用，仍无法判断返回 None（进入澄清）。"""
        text = message or ""
        normalized = re.sub(r"[\s，。！？!?,.~～…、]+", "", text).lower()
        if not normalized:
            return None
        if normalized in SMALLTALK_ONLY:
            return "chitchat"
        asks_order_status = any(hint in text for hint in ("到哪", "物流", "快递", "轨迹", "状态", "详情", "签收"))
        if slots.get("orderNo") or slots.get("trackingNo"):
            return "order"
        if any(hint in text for hint in ORDER_QUERY_HINTS):
            if any(hint in text for hint in AFTER_SALE_ACTION_HINTS) and not asks_order_status:
                return "after_sale"
            return "order"
        if any(hint in text for hint in AFTER_SALE_ACTION_HINTS):
            return "after_sale"
        if any(hint in text for hint in AFTER_SALE_HINTS):
            asks_policy = any(hint in text for hint in AFTER_SALE_POLICY_HINTS)
            return "knowledge" if asks_policy else "after_sale"
        if _has_activity_intent(text):
            return "activity"
        if any(hint in text for hint in RECOMMEND_HINTS):
            return "recommend"
        if slots.get("productKeyword") and (
            any(hint in text for hint in PRODUCT_INQUIRY_HINTS)
            or any(hint in text for hint in ("想买", "想了解", "看看"))
        ):
            return "product"
        if any(hint in text for hint in POLICY_KEYWORDS):
            return "knowledge"
        if any(hint in text for hint in PRODUCT_INQUIRY_HINTS):
            return "product"
        return None

    @staticmethod
    def _is_unclear_input(message: str) -> bool:
        """无意义/乱码/语气词输入：即使模型高置信度判为闲聊，也强制走澄清/转人工降级链。"""
        normalized = re.sub(r"[\s，。！？!?,.~～…、]+", "", message or "").lower()
        if not normalized:
            return True
        if normalized in SMALLTALK_ONLY:
            return False
        interjections = set("嗯啊哦呃额唔喔噢呀嘛啦")
        if len(normalized) >= 2 and all(ch in interjections for ch in normalized):
            return True
        return len(normalized) >= 4 and len(set(normalized)) <= 2 and not all(ch in "哈嘿呵" for ch in normalized)

    @staticmethod
    def _after_sale_issue_type(message: str) -> str:
        text = message or ""
        for issue_type, keywords in AFTER_SALE_ISSUE_KEYWORDS.items():
            if any(keyword in text for keyword in keywords):
                return issue_type
        return "OTHER"

    # ---------- 槽位与规则兜底 ----------
    @staticmethod
    def _extract_slots(user_message: str, llm_slots: dict[str, Any] | None) -> dict[str, str]:
        message = user_message or ""
        raw = llm_slots if isinstance(llm_slots, dict) else {}
        slots: dict[str, str] = {}

        order_no = raw.get("orderNo") or raw.get("order_no") or ""
        order_no = str(order_no).strip().upper()
        if not order_no:
            match = ORDER_NO_RE.search(message)
            if match:
                order_no = match.group(1).upper()
        if order_no:
            slots["orderNo"] = order_no

        tracking_no = raw.get("trackingNo") or raw.get("tracking_no") or ""
        tracking_no = str(tracking_no).strip().upper()
        if not tracking_no:
            match = TRACKING_NO_RE.search(message)
            if match:
                tracking_no = match.group(1).upper()
        if tracking_no:
            slots["trackingNo"] = tracking_no

        keyword = str(raw.get("productKeyword") or raw.get("product_keyword") or "").strip()
        if not keyword:
            for alias, canonical in PRODUCT_ALIASES:
                if alias in message:
                    keyword = canonical
                    break
        if keyword:
            slots["productKeyword"] = keyword[:50]

        time_ref = str(raw.get("timeRef") or raw.get("time_ref") or "").strip()
        if time_ref not in TIME_REF_DAYS:
            match = TIME_REF_RE.search(message)
            time_ref = match.group(1) if match else ""
        if time_ref in TIME_REF_DAYS:
            slots["timeRef"] = time_ref

        amount = str(raw.get("amount") or raw.get("orderAmount") or "").strip()
        if not amount:
            match = AMOUNT_RE.search(message)
            if match:
                amount = match.group(1)
        if amount:
            number = re.search(r"\d{1,8}(?:\.\d{1,2})?", amount)
            amount = number.group(0) if number else ""
        if amount and AMOUNT_VALUE_RE.match(amount):
            slots["amount"] = amount
        return slots

    @staticmethod
    def _is_order_list_query(message: str) -> bool:
        text = message or ""
        return any(hint in text for hint in ORDER_LIST_HINTS)

    @staticmethod
    def _resolve_route(route: str, slots: dict[str, str], user_message: str) -> str:
        normalized = route if route in ALLOWED_ROUTES else "knowledge"
        if normalized == "abort":
            # 自我介绍/偏好自述等正常个人表达若被模型误判为 abort，规则纠偏为闲聊（注入/越界已被 InputGuard 拦截）
            self_intro = re.search(
                r"(?:我叫|我现在叫|我改名叫|以后叫我|我的名字|我的称呼|我的偏好|我的昵称|"
                r"我(?:现在|平时|一般|一直|通常)?(?:比较|很|最|更|特别)?(?:喜欢|不喜欢|偏好|偏爱|讨厌))",
                user_message or "",
            )
            if self_intro:
                return "chitchat"
            return normalized
        message = user_message or ""
        has_order_id = bool(slots.get("orderNo") or slots.get("trackingNo"))
        has_order_hint = any(hint in message for hint in ORDER_QUERY_HINTS)
        wants_after_sale = normalized == "after_sale" or any(hint in message for hint in AFTER_SALE_HINTS)
        has_activity_hint = _has_activity_intent(message)
        if has_order_id:
            order_ask_hints = ("到哪", "物流", "快递", "轨迹", "状态", "详情", "签收")
            if not wants_after_sale or any(hint in message for hint in order_ask_hints):
                return "order"
        if normalized == "after_sale":
            # 政策咨询/操作指引（“怎么退”“退货流程”等）走知识库 RAG，不直接按售后动作兜底
            asks_policy = any(hint in message for hint in AFTER_SALE_POLICY_HINTS)
            asks_action = any(hint in message for hint in AFTER_SALE_ACTION_HINTS)
            if asks_policy and not asks_action:
                return "knowledge"
            return normalized
        if has_order_hint and not wants_after_sale:
            return "order"
        if has_activity_hint and not wants_after_sale and normalized in (
            "knowledge",
            "chitchat",
            "activity",
            "product",
        ):
            return "activity"
        if slots.get("productKeyword") and normalized in ("knowledge", "product", "chitchat"):
            # 自我介绍/偏好自述中的商品词（如“我喜欢衣服/户外运动”）不应被强制改判为商品查询
            preference_declaration = re.search(
                r"(?:我叫|我现在叫|我改名叫|以后叫我|我喜欢|我不喜欢|我的名字|我的偏好|我偏好|我平时)",
                message,
            )
            product_inquiry = re.search(
                r"(?:颜色|规格|价格|多少钱|库存|有货|缺货|参数|型号|尺码|材质|怎么样|有哪些|哪个好|推荐|想买|想了解)",
                message,
            )
            if normalized == "product" or not preference_declaration or product_inquiry:
                return "product"
        return normalized

    @staticmethod
    def _iso_now() -> str:
        return datetime.now(SHANGHAI).isoformat(timespec="seconds")

    @staticmethod
    def _tool_call_entry(
        tool_name: str,
        args: dict[str, Any],
        result_summary: str,
        status: str,
        error_code: str | None,
        started: float,
    ) -> dict[str, Any]:
        return {
            "toolName": tool_name,
            "argsJson": args,
            "resultSummary": result_summary,
            "status": status,
            "errorCode": error_code,
            "latencyMs": max(0, int((time.monotonic() - started) * 1000)),
            "createdAt": AgentNodes._iso_now(),
        }

    @staticmethod
    def _order_date(order_item: dict[str, Any]):
        raw = order_item.get("createdAt")
        if not raw:
            return None
        try:
            parsed = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=SHANGHAI)
        return parsed.astimezone(SHANGHAI).date()

    @classmethod
    def _matches_time_ref(cls, order_item: dict[str, Any], time_ref: str) -> bool:
        days = TIME_REF_DAYS.get(time_ref)
        if days is None:
            return True
        order_date = cls._order_date(order_item)
        if order_date is None:
            return False
        target = datetime.now(SHANGHAI).date() - timedelta(days=days)
        return order_date == target

    @staticmethod
    def _short_time(value: Any) -> str:
        text = str(value or "")
        if len(text) >= 16 and "T" in text:
            return text[:16].replace("T", " ")
        return text

    # ---------- InputGuard ----------
    async def input_guard(self, state: AgentState) -> dict[str, Any]:
        writer = get_stream_writer()
        user_message = (state.get("user_message") or "").strip()
        max_chars = self._reply_max_chars(state)
        if any(pattern.search(user_message) for pattern in INJECTION_PATTERNS):
            return self._blocked(writer, REFUSAL_INJECTION, "prompt_injection", max_chars)
        if any(pattern.search(user_message) for pattern in OUT_OF_SCOPE_PATTERNS):
            return self._blocked(writer, REFUSAL_OUT_OF_SCOPE, "out_of_scope", max_chars)

        masked, changed = mask_pii(user_message)
        if changed:
            return {
                "user_message": masked,
                "input_guard": {"passed": True, "action": "rewrite", "reason": "pii_masked"},
            }
        return {"input_guard": {"passed": True, "action": "allow", "reason": None}}

    def _blocked(self, writer: Any, text: str, reason: str, max_chars: int) -> dict[str, Any]:
        reply = text[:max_chars]
        writer({"type": "token", "delta": reply})
        return {
            "input_guard": {"passed": False, "action": "blocked", "reason": reason},
            "draft_answer": reply,
            "final_answer": reply,
            "finish_reason": "refused",
        }

    def _answer_memory_query(
        self, writer: Any, state: AgentState, user_message: str, max_chars: int
    ) -> dict[str, Any] | None:
        """无记忆服务时，对“我之前问过什么/我叫什么”类问题基于真实历史确定性回答，避免编造记忆。"""
        if not NAME_QUERY_RE.search(user_message) and not MEMORY_QUERY_RE.search(user_message):
            return None
        history = state.get("history") or []
        previous_user = [
            " ".join((turn.get("content") or "").split())
            for turn in history
            if turn.get("role") == "user" and (turn.get("content") or "").strip()
        ]
        if NAME_QUERY_RE.search(user_message):
            name = None
            for text in previous_user:
                matches = RECALLED_NAME_RE.findall(text)
                if matches:
                    name = matches[-1]
            if name:
                reply = f"你在这个会话里告诉过我，你叫{name}呀～ 😊"
            elif not previous_user:
                reply = "这是我们当前会话的开始，你还没有告诉我你的名字哦～ 可以再告诉我一次吗？😊"
            else:
                reply = "我目前只记得本会话最近几轮的对话，里面没有看到你的名字呢～ 可以再告诉我一次吗？😊"
        elif not previous_user:
            reply = "这是我们当前会话的第一条消息，我这边还没有你之前的提问记录哦～ 你可以直接告诉我你现在想问什么 😊"
        else:
            shown = previous_user[-3:]
            listing = "；".join(f"{idx}. {text[:40]}" for idx, text in enumerate(shown, start=1))
            prefix = "我目前只记得本会话最近几轮的对话，" if len(history) >= 10 else "在这个会话里，"
            reply = f"{prefix}你之前问过：{listing}"
        emit = reply[:max_chars]
        writer({"type": "token", "delta": emit})
        return {
            "input_guard": {"passed": False, "action": "answer", "reason": "memory_query"},
            "memory_command": {"action": "recall", "recallKind": "history"},
            "draft_answer": emit,
            "final_answer": emit,
            "finish_reason": "completed",
        }

    # ---------- MemoryLoad ----------
    async def memory_load(self, state: AgentState) -> dict[str, Any]:
        writer = get_stream_writer()
        message = (state.get("user_message") or "").strip()
        max_chars = self._reply_max_chars(state)
        user_id = str(state.get("user_id") or "")
        conversation_id = str(state.get("conversation_id") or "")
        empty = {
            "short_memory": {},
            "profile_conflict": {"level": 0, "pending": None},
            "memory_decision": {"needLongTerm": False, "query": message, "reason": "no_memory"},
            "long_memories": [],
            "memory_command": None,
        }
        if self._memory is None or not getattr(self._memory, "enabled", False) or not user_id:
            fallback = self._answer_memory_query(writer, state, message, max_chars)
            return fallback if fallback is not None else empty
        try:
            short = await self._memory.load_short(conversation_id, user_id)
            profile_status: dict[str, Any] = {"level": 0, "pending": None}
            status_fn = getattr(self._memory, "profile_conflict_status", None)
            if status_fn is not None:
                try:
                    profile_status = await status_fn(user_id)
                except Exception:  # noqa: BLE001
                    logger.warning("profile conflict status failed requestId=%s", state.get("request_id"))
            pending = profile_status.get("pending") if isinstance(profile_status, dict) else None
            if isinstance(pending, dict) and pending.get("after_value"):
                decision = self._profile_reply_decision(message, pending)
                if decision is not None:
                    resolver = getattr(self._memory, "resolve_pending_profile", None)
                    reply = ""
                    if resolver is not None:
                        reply = await resolver(
                            user_id,
                            confirm=decision,
                            conversation_id=conversation_id,
                            request_id=str(state.get("request_id") or ""),
                        )
                    if reply:
                        emit = reply[:max_chars]
                        writer({"type": "token", "delta": emit})
                        return {
                            "input_guard": {"passed": False, "action": "answer", "reason": "memory_command"},
                            "short_memory": short.to_state() if short else {},
                            "profile_conflict": {"level": 0, "pending": None},
                            "memory_command": {"action": "profile_confirm", "confirmed": decision},
                            "draft_answer": emit,
                            "final_answer": emit,
                            "finish_reason": "completed",
                        }
            command = self._memory.parse_command(message)
            if command is not None:
                reply = await self._memory.execute_command(
                    command,
                    user_id=user_id,
                    conversation_id=conversation_id,
                    message=message,
                    history=state.get("history") or [],
                    short_memory=short,
                )
                if reply is not None:
                    emit = reply[:max_chars]
                    writer({"type": "token", "delta": emit})
                    reason = "memory_query" if command.action == "recall" else "memory_command"
                    return {
                        "input_guard": {"passed": False, "action": "answer", "reason": reason},
                        "short_memory": short.to_state() if short else {},
                        "profile_conflict": profile_status,
                        "memory_command": command.to_state(),
                        "draft_answer": emit,
                        "final_answer": emit,
                        "finish_reason": "completed",
                    }
            decision = self._memory.judge(message)
            long_memories: list[dict[str, Any]] = []
            if decision.need_long_term:
                recalled = await self._memory.recall(user_id, decision.query)
                long_memories = [item.to_state() for item in recalled]
            return {
                "short_memory": short.to_state() if short else {},
                "profile_conflict": profile_status,
                "memory_decision": decision.to_state(),
                "long_memories": long_memories,
                "memory_command": None,
            }
        except Exception:  # noqa: BLE001 - 记忆失败降级为无记忆，不阻塞回答
            logger.exception("memory_load failed requestId=%s", state.get("request_id"))
            fallback = self._answer_memory_query(writer, state, message, max_chars)
            return fallback if fallback is not None else empty

    @staticmethod
    def _profile_reply_decision(message: str, pending: dict[str, Any]) -> bool | None:
        """识别用户对第二层追问（画像确认）的回复：True 确认 / False 拒绝 / None 非确认回复。"""
        text = (message or "").strip()
        if not text:
            return None
        if PROFILE_REJECT_RE.match(text):
            return False
        if PROFILE_CONFIRM_RE.match(text):
            return True
        if text in ("更新", "按最新更新", "按新的记", "按最新的记"):
            return True
        key = str(pending.get("memory_key") or "")
        after = str(pending.get("after_value") or "")
        before = str(pending.get("before_value") or "")
        if key == "nickname" and len(text) <= 12:
            after_name = re.sub(r"^(?:我)?(?:现在|以后|今后)?(?:叫|改名为|改名叫)", "", after).strip()
            before_name = re.sub(r"^(?:我)?(?:现在|以后|今后)?(?:叫|改名为|改名叫)", "", before).strip()
            call_match = re.match(r"^(?:以后|今后|就)?叫我(.+?)(?:吧|就好|就行)?$", text)
            if call_match:
                name = call_match.group(1).strip()
                if after_name and name == after_name:
                    return True
                if before_name and name == before_name:
                    return False
            if after_name and text == after_name:
                return True
            if before_name and text == before_name and before_name != after_name:
                return False
        return None

    # ---------- Supervisor（意图识别 + 置信度/规则兜底/转人工降级链） ----------
    async def supervisor(self, state: AgentState) -> dict[str, Any]:
        user_message = state.get("user_message", "")
        request_id = state.get("request_id")
        short = state.get("short_memory") or {}
        task_state = short.get("taskState") if isinstance(short.get("taskState"), dict) else {}
        pre_handoff = self._pre_route_handoff(user_message, task_state)
        if pre_handoff is not None:
            logger.info(
                "supervisor handoff precheck requestId=%s reasonCode=%s",
                request_id,
                pre_handoff.get("reasonCode"),
            )
            return {
                "intent": {
                    **self._intent("handoff", translated_query=user_message, confidence=1.0),
                    "source": "handoff",
                },
                "handoff": pre_handoff,
            }

        # 三层降级（一）：画像/称呼频繁更换 → 第二层追问确认；已不可靠 → 第三层转人工
        profile_conflict = state.get("profile_conflict") if isinstance(state.get("profile_conflict"), dict) else {}
        try:
            profile_level = int(profile_conflict.get("level") or 0)
        except (TypeError, ValueError):
            profile_level = 0
        pending_profile = (
            profile_conflict.get("pending") if isinstance(profile_conflict.get("pending"), dict) else None
        )
        clarify_slots = self._extract_slots(user_message, {})
        if profile_level >= 1 and self._is_profile_related(user_message):
            if profile_level >= 2:
                logger.info("supervisor profile churn handoff requestId=%s", request_id)
                return {
                    "intent": {
                        **self._intent("handoff", translated_query=user_message, confidence=1.0),
                        "source": "handoff",
                    },
                    "handoff": self._handoff_payload(
                        HandoffReasonCode.PROFILE_CHURN.value,
                        "用户称呼/偏好在短时间内频繁变更，需人工协助确认",
                    ),
                }
            question = self._profile_confirm_question(pending_profile or {})
            logger.info("supervisor profile confirm clarify requestId=%s", request_id)
            return {
                "intent": self._clarify_intent(
                    question=question,
                    reason="profile_confirm",
                    for_route="profile",
                    rewritten=user_message,
                    slots=clarify_slots,
                )
            }

        # 三层降级（二）：同一问题反复提问 → 第二次追问确认；第三次转人工
        repeat_count, repeat_route = self._repeat_question_info(user_message, task_state)
        if repeat_count >= 2:
            logger.info(
                "supervisor repeated-question handoff requestId=%s repeatCount=%d route=%s",
                request_id,
                repeat_count,
                repeat_route,
            )
            return {
                "intent": {
                    **self._intent("handoff", translated_query=user_message, confidence=1.0),
                    "source": "handoff",
                },
                "handoff": self._handoff_payload(
                    HandoffReasonCode.REPEATED_QUESTION.value, "同一问题被多次重复提问，需人工进一步协助"
                ),
            }
        if repeat_count == 1:
            # 退换货类换述追问统一用售后细化说明（含政策要点 + 转人工选项），不受首轮 knowledge/after_sale 分流影响
            clarify_key = (
                "after_sale"
                if self._repeat_topic(user_message) == "after_sale"
                else (repeat_route or "default")
            )
            question = REPEAT_CLARIFY_QUESTIONS.get(clarify_key) or REPEAT_CLARIFY_QUESTIONS["default"]
            logger.info(
                "supervisor repeated-question clarify requestId=%s route=%s",
                request_id,
                clarify_key,
            )
            return {
                "intent": self._clarify_intent(
                    question=question,
                    reason="repeated_question",
                    for_route=clarify_key,
                    rewritten=user_message,
                    slots=clarify_slots,
                )
            }

        raw = ""
        llm_failed = False
        try:
            messages = build_router_messages(state.get("history") or [], user_message)
            async for delta in self._llm.stream_chat(messages, temperature=0.0, max_tokens=200):
                raw += delta
        except LlmError as exc:
            # 路由模型不可用时进入规则兜底，模型错误留给 Composer 统一降级/报错
            logger.warning("supervisor llm error requestId=%s code=%s", request_id, exc.code)
            llm_failed = True
        except Exception:  # noqa: BLE001
            logger.exception("supervisor failed requestId=%s", request_id)
            llm_failed = True

        data = None if llm_failed else _parse_route_json(raw)
        threshold = float(self._settings.handoff_confidence_threshold)
        rewritten = user_message
        slots: dict[str, str] = {}
        confidence = 0.0
        llm_route = ""
        if data is not None:
            candidate = str(data.get("route") or "").strip().lower()
            if candidate in ALLOWED_ROUTES:
                llm_route = candidate
            rewritten = str(data.get("rewritten_query") or data.get("rewrittenQuery") or "").strip() or user_message
            raw_slots = data.get("slots") if isinstance(data.get("slots"), dict) else {}
            slots = self._extract_slots(user_message, raw_slots)
            try:
                confidence = float(data.get("confidence", 0.8))
            except (TypeError, ValueError):
                confidence = 0.8
            confidence = max(0.0, min(confidence, 1.0))

        if self._is_unclear_input(user_message) and llm_route:
            # 乱码/无意义输入不采信模型高置信度闲聊路由，交给规则兜底 → 澄清/转人工
            logger.info(
                "supervisor unclear input requestId=%s llm_route=%s confidence=%.2f",
                request_id,
                llm_route,
                confidence,
            )
            llm_route = ""

        if llm_route and confidence >= threshold:
            route = self._resolve_route(llm_route, slots, user_message)
            return {
                "intent": {
                    "route": route,
                    "confidence": confidence,
                    "rewritten_query": rewritten,
                    "slots": slots,
                    "source": "llm",
                }
            }

        # 解析失败 / 低置信度 → 规则兜底（订单号/快递单号/订单/售后/活动/商品/推荐/政策/寒暄）
        if not slots:
            slots = self._extract_slots(user_message, {})
        rule_route = self._rule_classify(user_message, slots)
        if rule_route is not None:
            logger.info(
                "supervisor rule fallback requestId=%s route=%s llm_route=%s confidence=%.2f",
                request_id,
                rule_route,
                llm_route,
                confidence,
            )
            return {
                "intent": {
                    "route": rule_route,
                    "confidence": max(confidence, 0.7),
                    "rewritten_query": rewritten,
                    "slots": slots,
                    "source": "rule_fallback",
                    "parse_failed": data is None,
                }
            }

        # 仍不确定 → 两级降级：首次细致澄清（不推转人工）→ 再次模糊抛出转人工选项 → 仍未解决则人工兜底
        try:
            clarify_count = int(task_state.get("clarifyCount") or 0)
        except (TypeError, ValueError):
            clarify_count = 0
        max_clarify = max(2, int(self._settings.clarify_max_count) + 1)
        if clarify_count >= max_clarify:
            return {
                "intent": {
                    "route": "handoff",
                    "confidence": confidence,
                    "rewritten_query": rewritten,
                    "slots": slots,
                    "source": "handoff",
                },
                "handoff": self._handoff_payload(
                    HandoffReasonCode.LOW_CONFIDENCE.value, "多次澄清后仍无法明确用户需求"
                ),
            }
        if bool(task_state.get("clarifyPending")) or clarify_count >= 1:
            logger.info(
                "supervisor handoff-offer clarify requestId=%s clarifyCount=%d", request_id, clarify_count
            )
            return {
                "intent": self._clarify_intent(
                    question=HANDOFF_OFFER_REPLY,
                    reason="handoff_offer",
                    for_route="default",
                    rewritten=rewritten,
                    slots=slots,
                    confidence=confidence,
                )
            }
        logger.info("supervisor clarify requestId=%s llm_route=%s confidence=%.2f", request_id, llm_route, confidence)
        return {
            "intent": {
                "route": "clarify",
                "confidence": confidence,
                "rewritten_query": rewritten,
                "slots": slots,
                "source": "clarify",
                "parse_failed": data is None,
            }
        }

    @staticmethod
    def _intent(route: str, *, translated_query: str, confidence: float) -> dict[str, Any]:
        return {"route": route, "confidence": confidence, "rewritten_query": translated_query, "slots": {}}

    # ---------- RetrievalDecision ----------
    @staticmethod
    def _needs_retrieval(route: str, query: str) -> tuple[bool, str]:
        if route != "knowledge":
            return False, "route_not_knowledge"
        normalized = re.sub(r"[\s，。！？!?,.~～…、]+", "", query or "")
        if not normalized:
            return False, "empty_query"
        if normalized.lower() in SMALLTALK_ONLY:
            return False, "smalltalk_only"
        return True, "knowledge_query"

    async def retrieval_decision(self, state: AgentState) -> dict[str, Any]:
        """是否检索判断：知识类问题且非纯寒暄 → 检索；否则直接生成（不产生 citation）。"""
        intent = state.get("intent") or {}
        route = str(intent.get("route") or "knowledge")
        query = (intent.get("rewritten_query") or state.get("user_message") or "").strip()
        need, reason = self._needs_retrieval(route, query)
        logger.info(
            "retrieval decision requestId=%s route=%s need=%s reason=%s",
            state.get("request_id"),
            route,
            need,
            reason,
        )
        return {"retrieval_decision": {"need": need, "query": query, "reason": reason}}

    # ---------- Knowledge ----------
    def _select_chunks_for_context(self, chunks: list[Any]) -> list[Any]:
        budget = max(1, int(self._settings.rag_context_max_chars or 3000))
        selected: list[Any] = []
        used = 0
        for chunk in chunks:
            cost = len(chunk.content or "")
            if selected and used + cost > budget:
                break
            selected.append(chunk)
            used += cost
        return selected

    async def knowledge(self, state: AgentState) -> dict[str, Any]:
        writer = get_stream_writer()
        intent = state.get("intent") or {}
        query = (intent.get("rewritten_query") or state.get("user_message") or "").strip()
        raw_query = (state.get("user_message") or "").strip()
        result = await self._run_knowledge_search(state, writer, query, raw_query)
        retrieval = result.get("retrieval") or {}
        if retrieval.get("error"):
            status = "unavailable"
        elif result.get("citations"):
            status = "completed"
        else:
            status = "refused"
        result["sub_agent"] = {"name": AgentName.KNOWLEDGE.value, "status": status, "steps": 1, "deniedTools": []}
        return result

    async def _run_knowledge_search(
        self, state: AgentState, writer: Any, query: str, raw_query: str
    ) -> dict[str, Any]:
        writer({"type": "tool_status", "tool": "knowledge_search", "status": "running", "label": "正在检索知识库"})

        if self._retriever is None:
            writer({"type": "tool_status", "tool": "knowledge_search", "status": "failed", "label": "知识库未配置"})
            return self._retrieval_result(query, [], error="retriever_unavailable")
        used_query = query
        try:
            chunks = await self._retriever.retrieve(query)
            if not chunks and raw_query and raw_query != query:
                # 改写 query 无命中时保留口语化原文做语义兜底
                chunks = await self._retriever.retrieve(raw_query)
                if chunks:
                    used_query = raw_query
        except Exception as exc:  # noqa: BLE001
            logger.warning("knowledge retrieval failed requestId=%s: %s", state.get("request_id"), exc)
            writer({"type": "tool_status", "tool": "knowledge_search", "status": "failed", "label": "知识库检索失败"})
            return self._retrieval_result(query, [], error="retrieval_failed")

        chunks = self._select_chunks_for_context(list(chunks or []))
        rerank_applied = any(getattr(chunk, "source", "") == "rerank" for chunk in chunks)
        logger.info(
            "knowledge result requestId=%s query=%r used_query=%r hits=%d "
            "rerank_enabled=%s rerank_applied=%s top_score=%.4f",
            state.get("request_id"),
            query,
            used_query,
            len(chunks),
            self._settings.rerank_enabled,
            rerank_applied,
            max((float(getattr(chunk, "score", 0.0)) for chunk in chunks), default=0.0),
        )
        if not chunks:
            writer({"type": "tool_status", "tool": "knowledge_search", "status": "success", "label": "未找到相关资料"})
            return self._retrieval_result(used_query, [], error=None, rerank_applied=False)

        citations: list[dict[str, Any]] = []
        for index, chunk in enumerate(chunks, start=1):
            snippet = " ".join(chunk.content.split())[:120]
            raw_source_url = getattr(chunk, "source_url", "") or ""
            if raw_source_url.startswith(("http://", "https://")):
                source_url = raw_source_url
            else:
                source_url = f"{self._settings.effective_web_base_url}/sources/{chunk.doc_no}"
            try:
                version = int(getattr(chunk, "version", 1) or 1)
            except (TypeError, ValueError):
                version = 1
            effective_at = getattr(chunk, "effective_at", None)
            citations.append(
                {
                    "index": index,
                    "docId": chunk.doc_id,
                    "docNo": chunk.doc_no,
                    "title": chunk.title,
                    "snippet": snippet,
                    "score": round(max(0.0, min(float(chunk.score), 1.0)), 4),
                    "sourceUrl": source_url,
                    "version": version,
                    "effectiveAt": effective_at if effective_at else None,
                    "content": chunk.content,
                }
            )
        writer({"type": "tool_status", "tool": "knowledge_search", "status": "success", "label": "已检索到相关资料"})
        event_citations = [{k: v for k, v in item.items() if k != "content"} for item in citations]
        writer({"type": "citation", "citations": event_citations})
        return self._retrieval_result(used_query, citations, error=None, rerank_applied=rerank_applied)

    def _retrieval_result(
        self,
        query: str,
        citations: list[dict[str, Any]],
        *,
        error: str | None,
        rerank_applied: bool | None = None,
    ) -> dict[str, Any]:
        retrieval = {
            "query": query,
            "strategy": "hybrid",
            "rerank_enabled": bool(self._settings.rerank_enabled),
            "rerank_applied": bool(rerank_applied),
            "candidates": [
                {"docId": c["docId"], "docNo": c["docNo"], "title": c["title"], "score": c["score"]}
                for c in citations
            ],
            "reranked": [
                {"docId": c["docId"], "docNo": c["docNo"], "title": c["title"], "score": c["score"]}
                for c in citations
            ],
            "hit_count": len(citations),
            "top_score": max((c["score"] for c in citations), default=0.0),
            "error": error,
        }
        return {"retrieval": retrieval, "citations": citations}

    # ---------- 订单/物流子 Agent ----------
    async def order(self, state: AgentState) -> dict[str, Any]:
        tools = self._agent_tools(AgentName.ORDER.value)
        result = await self._order_query(state, tools)
        return self._with_trace(result, AgentName.ORDER.value, tools)

    async def _order_query(self, state: AgentState, tools: Any) -> dict[str, Any]:
        writer = get_stream_writer()
        intent = state.get("intent") or {}
        message = state.get("user_message") or ""
        list_query = self._is_order_list_query(message)
        if list_query:
            # 订单总数/列表类问题优先走简单正则判定，忽略模型从历史继承的订单号/快递单号/时间槽位
            slots = self._extract_slots(message, {})
        else:
            slots = self._extract_slots(message, intent.get("slots") or {})
        order_no = slots.get("orderNo") or None
        tracking_no = slots.get("trackingNo") or None
        time_ref = slots.get("timeRef") or None
        request_id = state.get("request_id") or ""
        user_id = str(state.get("user_id") or "")
        entries: list[dict[str, Any]] = []

        if tools is None or not user_id:
            writer({"type": "tool_status", "tool": "order_query", "status": "failed", "label": "订单查询服务暂不可用"})
            result: dict[str, Any] = {
                "status": "unavailable",
                "orderNo": order_no,
                "orderUrl": order_url(self._settings, order_no) if order_no else None,
                "errorCode": "TOOL_UNAVAILABLE",
            }
            return {"order_result": result, "tool_calls": entries, "degrade_reasons": ["tool_unavailable"]}

        writer({"type": "tool_status", "tool": "order_query", "status": "running", "label": "正在查询订单信息"})
        try:
            resolved_order: dict[str, Any] | None = None
            list_mode = not order_no and not tracking_no and list_query
            if not order_no and not tracking_no:
                limit = 10 if list_mode else 5
                started = time.monotonic()
                try:
                    items, total = await tools.list_orders(user_id, request_id, limit=limit)
                    entries.append(
                        self._tool_call_entry(
                            "orders.list",
                            {"userId": user_id, "limit": limit},
                            f"返回 {len(items)} 条订单（共 {total} 个）",
                            "SUCCESS",
                            None,
                            started,
                        )
                    )
                except ToolNotFound:
                    entries.append(
                        self._tool_call_entry(
                            "orders.list",
                            {"userId": user_id, "limit": limit},
                            "未查到订单",
                            "SUCCESS",
                            "NOT_FOUND",
                            started,
                        )
                    )
                    items, total = [], 0
                if list_mode:
                    matched = (
                        [item for item in items if self._matches_time_ref(item, time_ref)]
                        if time_ref
                        else items
                    )
                    if not matched:
                        writer(
                            {
                                "type": "tool_status",
                                "tool": "order_query",
                                "status": "success",
                                "label": "暂无订单记录",
                            }
                        )
                        return {
                            "order_result": {
                                "status": "list",
                                "orders": [],
                                "total": 0 if time_ref else total,
                                "timeRef": time_ref,
                            },
                            "tool_calls": entries,
                        }
                    writer(
                        {
                            "type": "tool_status",
                            "tool": "order_query",
                            "status": "success",
                            "label": "已查到订单列表",
                        }
                    )
                    return {
                        "order_result": {
                            "status": "list",
                            "orders": matched,
                            "total": len(matched) if time_ref else total,
                            "listedCount": len(matched),
                            "timeRef": time_ref,
                        },
                        "tool_calls": entries,
                    }
                if time_ref:
                    candidate = next((item for item in items if self._matches_time_ref(item, time_ref)), None)
                else:
                    candidate = items[0] if items else None
                if candidate is None:
                    writer({"type": "tool_status", "tool": "order_query", "status": "success", "label": "未查到该订单"})
                    return {
                        "order_result": {
                            "status": "not_found",
                            "orderNo": None,
                            "timeRef": time_ref,
                            "message": "未查到该订单",
                        },
                        "tool_calls": entries,
                    }
                resolved_order = candidate
                order_no = str(candidate.get("orderNo") or "").strip() or None
            elif tracking_no and not order_no:
                started = time.monotonic()
                try:
                    items, _ = await tools.list_orders(user_id, request_id, tracking_no=tracking_no, limit=5)
                    entries.append(
                        self._tool_call_entry(
                            "orders.list",
                            {"userId": user_id, "trackingNo": tracking_no, "limit": 5},
                            f"返回 {len(items)} 条订单",
                            "SUCCESS",
                            None,
                            started,
                        )
                    )
                except ToolNotFound:
                    entries.append(
                        self._tool_call_entry(
                            "orders.list",
                            {"userId": user_id, "trackingNo": tracking_no, "limit": 5},
                            "未查到该订单",
                            "SUCCESS",
                            "NOT_FOUND",
                            started,
                        )
                    )
                    items = []
                if not items:
                    writer({"type": "tool_status", "tool": "order_query", "status": "success", "label": "未查到该订单"})
                    return {
                        "order_result": {
                            "status": "not_found",
                            "orderNo": None,
                            "trackingNo": tracking_no,
                            "message": "未查到该订单",
                        },
                        "tool_calls": entries,
                    }
                resolved_order = items[0]
                order_no = str(resolved_order.get("orderNo") or "").strip() or None

            if not order_no:
                writer({"type": "tool_status", "tool": "order_query", "status": "success", "label": "未查到该订单"})
                return {
                    "order_result": {"status": "not_found", "orderNo": None, "message": "未查到该订单"},
                    "tool_calls": entries,
                }

            detail: dict[str, Any] = {}
            started = time.monotonic()
            detail_args = {"orderNo": order_no, "userId": user_id}
            try:
                detail = await tools.get_order_detail(order_no, user_id, request_id)
                entries.append(
                    self._tool_call_entry("orders.detail", detail_args, "查到订单详情", "SUCCESS", None, started)
                )
            except ToolNotFound:
                entries.append(
                    self._tool_call_entry("orders.detail", detail_args, "未查到该订单", "SUCCESS", "NOT_FOUND", started)
                )
                writer({"type": "tool_status", "tool": "order_query", "status": "success", "label": "未查到该订单"})
                return {
                    "order_result": {"status": "not_found", "orderNo": order_no, "message": "未查到该订单"},
                    "tool_calls": entries,
                }
            except ToolError as exc:
                entries.append(
                    self._tool_call_entry("orders.detail", detail_args, "订单详情查询失败", "FAILED", exc.code, started)
                )
                raise

            logistics: dict[str, Any] | None = None
            started = time.monotonic()
            logistics_args = {"orderNo": order_no, "userId": user_id}
            try:
                logistics = await tools.get_logistics(order_no, user_id, request_id)
                traces = logistics.get("traces") if isinstance(logistics, dict) else []
                trace_count = len(traces) if isinstance(traces, list) else 0
                entries.append(
                    self._tool_call_entry(
                        "orders.logistics", logistics_args, f"返回 {trace_count} 条物流轨迹", "SUCCESS", None, started
                    )
                )
            except ToolNotFound:
                entries.append(
                    self._tool_call_entry(
                        "orders.logistics", logistics_args, "未查到物流轨迹", "SUCCESS", "NOT_FOUND", started
                    )
                )
                logistics = None
            except ToolError as exc:
                entries.append(
                    self._tool_call_entry(
                        "orders.logistics", logistics_args, "物流轨迹查询失败", "FAILED", exc.code, started
                    )
                )
                logistics = None

            order_obj = detail.get("order") if isinstance(detail.get("order"), dict) else None
            order_obj = order_obj or resolved_order or {}
            summary = detail.get("logisticsSummary") if isinstance(detail.get("logisticsSummary"), dict) else None
            if logistics is None and summary:
                latest = summary.get("latestTrace") if isinstance(summary.get("latestTrace"), dict) else None
                logistics = {
                    "orderNo": order_no,
                    "orderStatus": order_obj.get("status"),
                    "carrier": summary.get("carrier") or order_obj.get("carrier"),
                    "trackingNo": summary.get("trackingNo") or order_obj.get("trackingNo"),
                    "traces": [latest] if latest else [],
                }
            url = order_url(self._settings, order_no)
            writer({"type": "tool_status", "tool": "order_query", "status": "success", "label": "已查到订单信息"})
            return {
                "order_result": {
                    "status": "found",
                    "orderNo": order_no,
                    "order": order_obj,
                    "logistics": logistics or {},
                    "orderUrl": url,
                },
                "tool_calls": entries,
            }
        except ToolError as exc:
            writer({"type": "tool_status", "tool": "order_query", "status": "failed", "label": "订单查询服务暂不可用"})
            return {
                "order_result": {
                    "status": "unavailable",
                    "orderNo": order_no,
                    "errorCode": exc.code,
                    "orderUrl": order_url(self._settings, order_no) if order_no else None,
                },
                "tool_calls": entries,
                "degrade_reasons": ["tool_unavailable"],
            }

    # ---------- 商品/导购子 Agent ----------
    def _build_product_cards(self, items: list[Any], max_cards: int = 5) -> list[dict[str, Any]]:
        """同一商品（productId）只生成一张卡片，SKU/规格聚合到 skus，避免同一商品重复卡片。"""
        cards: list[dict[str, Any]] = []
        for product in items:
            if not isinstance(product, dict):
                continue
            if len(cards) >= max_cards:
                break
            product_id = str(product.get("productId") or "").strip()
            url = product_url(self._settings, product_id) if product_id else None
            skus = product.get("skus") if isinstance(product.get("skus"), list) else []
            sku_cards: list[dict[str, Any]] = []
            prices: list[str] = []
            for sku in skus:
                if not isinstance(sku, dict):
                    continue
                price = str(sku.get("price") or "")
                sku_cards.append(
                    {
                        "skuId": str(sku.get("skuId") or ""),
                        "skuName": str(sku.get("name") or ""),
                        "price": price,
                        "stockStatus": str(sku.get("stockStatus") or ""),
                    }
                )
                if price:
                    prices.append(price)
            if not sku_cards:
                continue
            prices.sort(key=lambda value: float(value) if value.replace(".", "", 1).isdigit() else 0.0)
            min_price = str(product.get("minPrice") or (prices[0] if prices else ""))
            max_price = str(product.get("maxPrice") or (prices[-1] if prices else ""))
            in_stock = product.get("inStock")
            if not isinstance(in_stock, bool):
                in_stock = any(item.get("stockStatus") != "OUT_OF_STOCK" for item in sku_cards)
            cards.append(
                {
                    "productId": product_id,
                    "name": str(product.get("name") or ""),
                    "category": str(product.get("category") or ""),
                    "brand": str(product.get("brand") or ""),
                    "minPrice": min_price,
                    "maxPrice": max_price,
                    "imageUrl": product.get("mainImageUrl") or None,
                    "productUrl": url,
                    "inStock": in_stock,
                    "skus": sku_cards,
                }
            )
        return cards

    async def product(self, state: AgentState) -> dict[str, Any]:
        tools = self._agent_tools(AgentName.SHOPPING.value)
        result = await self._product_query(state, tools)
        return self._with_trace(result, AgentName.SHOPPING.value, tools)

    async def _product_query(self, state: AgentState, tools: Any) -> dict[str, Any]:
        writer = get_stream_writer()
        intent = state.get("intent") or {}
        slots = self._extract_slots(state.get("user_message") or "", intent.get("slots") or {})
        keyword = slots.get("productKeyword") or ""
        if not keyword:
            keyword = self._extract_slots(str(intent.get("rewritten_query") or ""), {}).get("productKeyword") or ""
        request_id = state.get("request_id") or ""
        entries: list[dict[str, Any]] = []
        if not keyword:
            return {
                "product_result": {"status": "no_keyword", "keyword": ""},
                "product_cards": [],
                "tool_calls": entries,
            }
        if tools is None:
            writer(
                {"type": "tool_status", "tool": "product_search", "status": "failed", "label": "商品查询服务暂不可用"}
            )
            return {
                "product_result": {"status": "unavailable", "keyword": keyword, "errorCode": "TOOL_UNAVAILABLE"},
                "product_cards": [],
                "tool_calls": entries,
                "degrade_reasons": ["tool_unavailable"],
            }

        writer({"type": "tool_status", "tool": "product_search", "status": "running", "label": "正在查询商品信息"})
        started = time.monotonic()
        args = {"keyword": keyword, "limit": 5}
        try:
            items = await tools.search_products(keyword, request_id, limit=5)
            entries.append(
                self._tool_call_entry("products.search", args, f"返回 {len(items)} 个商品", "SUCCESS", None, started)
            )
        except ToolError as exc:
            entries.append(self._tool_call_entry("products.search", args, "商品查询失败", "FAILED", exc.code, started))
            writer(
                {"type": "tool_status", "tool": "product_search", "status": "failed", "label": "商品查询服务暂不可用"}
            )
            return {
                "product_result": {"status": "unavailable", "keyword": keyword, "errorCode": exc.code},
                "product_cards": [],
                "tool_calls": entries,
                "degrade_reasons": ["tool_unavailable"],
            }

        if not items:
            writer({"type": "tool_status", "tool": "product_search", "status": "success", "label": "未找到相关商品"})
            return {
                "product_result": {"status": "empty", "keyword": keyword},
                "product_cards": [],
                "tool_calls": entries,
            }

        cards = self._build_product_cards(items)
        writer({"type": "tool_status", "tool": "product_search", "status": "success", "label": "已查到商品信息"})
        primary_url = cards[0].get("productUrl") if cards else None
        return {
            "product_cards": cards,
            "product_result": {
                "status": "found" if cards else "empty",
                "mode": "product",
                "keyword": keyword,
                "cards": cards,
                "productUrl": primary_url,
            },
            "tool_calls": entries,
        }

    # ---------- 活动/优惠子 Agent ----------
    async def activity(self, state: AgentState) -> dict[str, Any]:
        tools = self._agent_tools(AgentName.ACTIVITY.value)
        result = await self._activity_query(state, tools)
        return self._with_trace(result, AgentName.ACTIVITY.value, tools)

    async def _activity_query(self, state: AgentState, tools: Any) -> dict[str, Any]:
        writer = get_stream_writer()
        intent = state.get("intent") or {}
        message = state.get("user_message") or ""
        slots = self._extract_slots(message, intent.get("slots") or {})
        amount = slots.get("amount") or None
        product_keyword = slots.get("productKeyword") or ""
        request_id = state.get("request_id") or ""
        entries: list[dict[str, Any]] = []

        if tools is None:
            writer(
                {"type": "tool_status", "tool": "activity_query", "status": "failed", "label": "活动查询服务暂不可用"}
            )
            return {
                "activity_result": {"status": "unavailable", "errorCode": "TOOL_UNAVAILABLE"},
                "tool_calls": entries,
                "degrade_reasons": ["tool_unavailable"],
            }

        writer({"type": "tool_status", "tool": "activity_query", "status": "running", "label": "正在查询活动信息"})
        try:
            product_id: str | None = None
            if product_keyword:
                started = time.monotonic()
                search_args = {"keyword": product_keyword, "limit": 1}
                try:
                    products = await tools.search_products(product_keyword, request_id, limit=1)
                    if products:
                        product_id = str(products[0].get("productId") or "").strip() or None
                    entries.append(
                        self._tool_call_entry(
                            "products.search", search_args, f"返回 {len(products)} 个商品", "SUCCESS", None, started
                        )
                    )
                except ToolError as exc:
                    entries.append(
                        self._tool_call_entry(
                            "products.search", search_args, "商品查询失败", "FAILED", exc.code, started
                        )
                    )

            active_args = {"productId": product_id, "includeEnded": True}
            started = time.monotonic()
            try:
                active = await tools.list_active_activities(
                    request_id, product_id=product_id, include_ended=True
                )
            except ToolError as exc:
                entries.append(
                    self._tool_call_entry(
                        "activities.active", active_args, "活动查询失败", "FAILED", exc.code, started
                    )
                )
                raise
            items = [item for item in (active.get("items") or []) if isinstance(item, dict)]
            recent_ended = [item for item in (active.get("recentEnded") or []) if isinstance(item, dict)]
            entries.append(
                self._tool_call_entry(
                    "activities.active", active_args, f"返回 {len(items)} 个进行中活动", "SUCCESS", None, started
                )
            )

            quote: dict[str, Any] | None = None
            if amount:
                quote_args = {"amount": amount, "productId": product_id}
                started = time.monotonic()
                try:
                    quote = await tools.quote_activity(amount, request_id, product_id=product_id)
                    entries.append(
                        self._tool_call_entry(
                            "activities.quote", quote_args, "已计算预估优惠与门槛差额", "SUCCESS", None, started
                        )
                    )
                except ToolError as exc:
                    entries.append(
                        self._tool_call_entry(
                            "activities.quote", quote_args, "优惠试算失败", "FAILED", exc.code, started
                        )
                    )
                    quote = None

            writer(
                {
                    "type": "tool_status",
                    "tool": "activity_query",
                    "status": "success",
                    "label": "暂无进行中的活动" if not items and not recent_ended else "已查到活动信息",
                }
            )
            return {
                "activity_result": {
                    "status": "ok",
                    "serverTime": active.get("serverTime"),
                    "activities": items,
                    "recentEnded": recent_ended,
                    "quote": quote,
                    "amount": amount,
                    "productId": product_id,
                },
                "tool_calls": entries,
            }
        except ToolError as exc:
            writer(
                {"type": "tool_status", "tool": "activity_query", "status": "failed", "label": "活动查询服务暂不可用"}
            )
            return {
                "activity_result": {"status": "unavailable", "errorCode": exc.code},
                "tool_calls": entries,
                "degrade_reasons": ["tool_unavailable"],
            }

    def _recommend_keywords(self, state: AgentState, slots: dict[str, str]) -> list[str]:
        """确定导购检索词：显式商品词优先（不混入无关偏好）；其次当前场景；最后历史偏好。"""
        intent = state.get("intent") or {}
        message = str(state.get("user_message") or "")
        positive_message = NEGATIVE_PREFERENCE_RE.sub("", message)
        literal: list[str] = []
        derived: list[str] = []

        def push(bucket: list[str], value: str) -> None:
            text = str(value or "").strip()[:50]
            if text and text not in bucket:
                bucket.append(text)

        def canonical_product(raw: str) -> str:
            return next((canonical for alias, canonical in PRODUCT_ALIASES if alias in raw), "")

        raw_keywords: list[str] = []
        if slots.get("productKeyword"):
            raw_keywords.append(str(slots.get("productKeyword") or ""))
        if not raw_keywords:
            rewritten_slots = self._extract_slots(str(intent.get("rewritten_query") or ""), {})
            if rewritten_slots.get("productKeyword"):
                raw_keywords.append(str(rewritten_slots.get("productKeyword") or ""))
        if not raw_keywords:
            message_slots = self._extract_slots(message, {})
            if message_slots.get("productKeyword"):
                raw_keywords.append(str(message_slots.get("productKeyword") or ""))
        # 消息中出现的具体商品别名（支持“耳机和充电宝”多商品）优先作为显式检索词
        for alias, canonical in PRODUCT_ALIASES:
            if alias in positive_message:
                push(literal, canonical)
        for raw in raw_keywords:
            raw_text = str(raw or "").strip()[:50]
            if not raw_text:
                continue
            canonical = canonical_product(raw_text)
            if canonical:
                push(literal, canonical)
                continue
            scenario = _scenario_targets(raw_text)
            if scenario:
                for target in scenario:
                    push(derived, target)
            else:
                push(literal, raw_text)
        if literal:
            return literal[:3]
        # 当前消息中的场景线索优先于历史偏好；避免问“打游戏装备”却按历史宅家推荐
        message_targets = _scenario_targets(positive_message)
        if message_targets:
            return message_targets[:3]
        for item in state.get("long_memories") or []:
            memory_text = str((item or {}).get("content") or "")
            # 明确“不喜欢/不要/讨厌”的记忆不能当作正向推荐依据
            if NEGATIVE_PREFERENCE_RE.search(memory_text):
                continue
            matched = False
            for alias, canonical in PRODUCT_ALIASES:
                if alias in memory_text:
                    push(derived, canonical)
                    matched = True
            if matched:
                continue
            for target in _scenario_targets(memory_text):
                push(derived, target)
        return derived[:3]

    async def recommend(self, state: AgentState) -> dict[str, Any]:
        tools = self._agent_tools(AgentName.SHOPPING.value)
        result = await self._recommend_query(state, tools)
        return self._with_trace(result, AgentName.SHOPPING.value, tools)

    async def _recommend_query(self, state: AgentState, tools: Any) -> dict[str, Any]:
        writer = get_stream_writer()
        intent = state.get("intent") or {}
        message = state.get("user_message") or ""
        slots = self._extract_slots(message, intent.get("slots") or {})
        request_id = state.get("request_id") or ""
        entries: list[dict[str, Any]] = []
        keywords = self._recommend_keywords(state, slots)

        if tools is None:
            writer(
                {"type": "tool_status", "tool": "product_search", "status": "failed", "label": "商品推荐服务暂不可用"}
            )
            return {
                "product_result": {"status": "unavailable", "mode": "recommend", "errorCode": "TOOL_UNAVAILABLE"},
                "product_cards": [],
                "tool_calls": entries,
                "degrade_reasons": ["tool_unavailable"],
            }

        writer({"type": "tool_status", "tool": "product_search", "status": "running", "label": "正在为你挑选商品"})
        collected: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        started = time.monotonic()
        args: dict[str, Any] = {"keywords": keywords, "limit": 5}
        try:
            for keyword in keywords:
                started = time.monotonic()
                args = {"keyword": keyword, "limit": 5}
                items = await tools.search_products(keyword, request_id, limit=5)
                entries.append(
                    self._tool_call_entry(
                        "products.search", args, f"返回 {len(items)} 个商品", "SUCCESS", None, started
                    )
                )
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    product_id = str(item.get("productId") or "").strip()
                    if product_id and product_id not in seen_ids:
                        seen_ids.add(product_id)
                        collected.append(item)
                if len(collected) >= 5:
                    break

            if not collected and keywords:
                # 关键词无匹配时拉取在售商品，用于如实告知在售类目/示例，绝不编造服装等不存在的商品
                started = time.monotonic()
                args = {"keyword": "", "limit": 10}
                available = await tools.search_products("", request_id, limit=10)
                entries.append(
                    self._tool_call_entry(
                        "products.search", args, f"返回 {len(available)} 个在售商品", "SUCCESS", None, started
                    )
                )
                categories: list[str] = []
                examples: list[str] = []
                for item in available:
                    if not isinstance(item, dict):
                        continue
                    category = str(item.get("category") or "").strip()
                    name = str(item.get("name") or "").strip()
                    if category and category not in categories:
                        categories.append(category)
                    if name and name not in examples:
                        examples.append(name)
                try:
                    started = time.monotonic()
                    full_categories = await tools.list_product_categories(request_id)
                    entries.append(
                        self._tool_call_entry(
                            "products.categories",
                            {},
                            f"返回 {len(full_categories)} 个类目",
                            "SUCCESS",
                            None,
                            started,
                        )
                    )
                    if full_categories:
                        categories = full_categories
                except ToolError:
                    pass
                if categories or examples:
                    writer(
                        {
                            "type": "tool_status",
                            "tool": "product_search",
                            "status": "success",
                            "label": "未找到相关商品",
                        }
                    )
                    return {
                        "product_result": {
                            "status": "no_match",
                            "mode": "recommend",
                            "keyword": "、".join(keywords),
                            "availableCategories": categories,
                            "availableExamples": examples[:4],
                            "catalogUrl": catalog_url(self._settings),
                        },
                        "product_cards": [],
                        "tool_calls": entries,
                    }

            if not collected and not keywords:
                started = time.monotonic()
                args = {"keyword": "", "limit": 10}
                available = await tools.search_products("", request_id, limit=10)
                entries.append(
                    self._tool_call_entry(
                        "products.search", args, f"返回 {len(available)} 个在售商品", "SUCCESS", None, started
                    )
                )
                collected = [item for item in available if isinstance(item, dict)]
        except ToolError as exc:
            entries.append(
                self._tool_call_entry("products.search", args, "商品推荐查询失败", "FAILED", exc.code, started)
            )
            writer(
                {"type": "tool_status", "tool": "product_search", "status": "failed", "label": "商品推荐服务暂不可用"}
            )
            return {
                "product_result": {"status": "unavailable", "mode": "recommend", "errorCode": exc.code},
                "product_cards": [],
                "tool_calls": entries,
                "degrade_reasons": ["tool_unavailable"],
            }

        cards = self._build_product_cards(collected)
        if not cards:
            writer({"type": "tool_status", "tool": "product_search", "status": "success", "label": "未找到相关商品"})
            return {
                "product_result": {
                    "status": "empty",
                    "mode": "recommend",
                    "keyword": "、".join(keywords),
                    "catalogUrl": catalog_url(self._settings),
                },
                "product_cards": [],
                "tool_calls": entries,
            }
        writer({"type": "tool_status", "tool": "product_search", "status": "success", "label": "已为你挑选商品"})
        primary_url = cards[0].get("productUrl") if cards else None
        return {
            "product_cards": cards,
            "product_result": {
                "status": "found",
                "mode": "recommend",
                "keyword": "、".join(keywords) if keywords else "在售商品",
                "cards": cards,
                "productUrl": primary_url,
                "catalogUrl": catalog_url(self._settings),
            },
            "tool_calls": entries,
        }

    async def after_sale(self, state: AgentState) -> dict[str, Any]:
        tools = self._agent_tools(AgentName.AFTER_SALE.value)
        result = await self._after_sale_query(state, tools)
        return self._with_trace(result, AgentName.AFTER_SALE.value, tools)

    async def _after_sale_query(self, state: AgentState, tools: Any) -> dict[str, Any]:
        writer = get_stream_writer()
        intent = state.get("intent") or {}
        message = state.get("user_message") or ""
        slots = self._extract_slots(message, intent.get("slots") or {})
        request_id = state.get("request_id") or ""
        user_id = str(state.get("user_id") or "")
        issue_type = self._after_sale_issue_type(message)
        agent_input = AfterSaleAgentInput(
            request_id=request_id,
            conversation_id=str(state.get("conversation_id") or ""),
            user_id=user_id,
            message=message,
            route=str(intent.get("route") or ""),
            slots=slots,
            rewritten_query=str(intent.get("rewritten_query") or ""),
            order_no=slots.get("orderNo") or "",
            issue_type=issue_type,
        )
        entries: list[dict[str, Any]] = []
        order_facts = ""
        resolved_order_no: str | None = agent_input.order_no or None
        after_sale_url: str | None = None
        degraded = False
        not_found = False

        if resolved_order_no and tools is not None and user_id:
            writer({"type": "tool_status", "tool": "order_query", "status": "running", "label": "正在查询订单信息"})
            started = time.monotonic()
            order_args = {"orderNo": resolved_order_no, "userId": user_id}
            try:
                detail = await tools.get_order_detail(resolved_order_no, user_id, request_id)
                entries.append(
                    self._tool_call_entry("orders.detail", order_args, "已查询订单详情", "SUCCESS", None, started)
                )
                order = detail.get("order") if isinstance(detail.get("order"), dict) else {}
                if order:
                    after_sale_url = order_url(self._settings, resolved_order_no)
                    order_facts, _ = self._format_order_context(
                        {
                            "orderNo": resolved_order_no,
                            "order": order,
                            "logistics": detail.get("logisticsSummary") or detail.get("logistics") or {},
                            "orderUrl": after_sale_url,
                        }
                    )
                writer({"type": "tool_status", "tool": "order_query", "status": "success", "label": "已查到订单信息"})
            except ToolNotFound:
                entries.append(
                    self._tool_call_entry("orders.detail", order_args, "未查到该订单", "SUCCESS", "NOT_FOUND", started)
                )
                not_found = True
                resolved_order_no = None
                writer({"type": "tool_status", "tool": "order_query", "status": "success", "label": "未查到该订单"})
            except ToolError as exc:
                entries.append(
                    self._tool_call_entry("orders.detail", order_args, "订单查询失败", "FAILED", exc.code, started)
                )
                degraded = True
                writer(
                    {"type": "tool_status", "tool": "order_query", "status": "failed", "label": "订单查询服务暂不可用"}
                )

        query = str(agent_input.rewritten_query or "").strip() or message
        if self._retriever is None:
            handoff = self._handoff_payload(HandoffReasonCode.LOW_CONFIDENCE.value, "知识库未配置，无法确认售后政策")
            output = AfterSaleAgentOutput(
                status="handoff",
                issue_type=issue_type,
                order_no=resolved_order_no,
                order_facts=order_facts,
                after_sale_url=after_sale_url,
                missing_order_no=not resolved_order_no and not not_found,
                handoff=HandoffPayload.model_validate(handoff),
            )
            return {
                "after_sale_result": output.model_dump(),
                "handoff": handoff,
                "tool_calls": entries,
                "degraded": degraded,
            }

        retrieval_result = await self._run_knowledge_search(state, writer, query, message)
        citations = retrieval_result.get("citations") or []
        if not citations:
            handoff = self._handoff_payload(HandoffReasonCode.LOW_CONFIDENCE.value, "未检索到售后政策依据")
            output = AfterSaleAgentOutput(
                status="handoff",
                issue_type=issue_type,
                order_no=resolved_order_no,
                order_facts=order_facts,
                after_sale_url=after_sale_url,
                missing_order_no=not resolved_order_no and not not_found,
                handoff=HandoffPayload.model_validate(handoff),
            )
            return {
                **retrieval_result,
                "after_sale_result": output.model_dump(),
                "handoff": handoff,
                "tool_calls": entries,
            }

        output = AfterSaleAgentOutput(
            status="completed",
            issue_type=issue_type,
            order_no=resolved_order_no,
            order_facts=order_facts,
            after_sale_url=after_sale_url,
            missing_order_no=not resolved_order_no and not not_found,
            degraded=degraded,
        )
        result: dict[str, Any] = {
            **retrieval_result,
            "after_sale_result": output.model_dump(),
            "tool_calls": entries,
        }
        if not_found:
            result["after_sale_result"]["orderNotFound"] = True
        if degraded:
            result["degraded"] = True
            result["degrade_reasons"] = ["tool_unavailable"]
        return result

    # ---------- 澄清 / 人工接入（P7 降级收敛） ----------
    async def clarify(self, state: AgentState) -> dict[str, Any]:
        writer = get_stream_writer()
        max_chars = self._reply_max_chars(state)
        short = state.get("short_memory") or {}
        task_state = short.get("taskState") if isinstance(short.get("taskState"), dict) else {}
        try:
            previous = int(task_state.get("clarifyCount") or 0)
        except (TypeError, ValueError):
            previous = 0
        intent = state.get("intent") or {}
        reason = str(intent.get("clarifyReason") or "low_confidence")
        question = str(intent.get("clarifyQuestion") or CLARIFY_REPLY)[:max_chars]
        clarify_input = ClarifyAgentInput(
            request_id=str(state.get("request_id") or ""),
            conversation_id=str(state.get("conversation_id") or ""),
            user_id=str(state.get("user_id") or ""),
            message=str(state.get("user_message") or ""),
            route="clarify",
            reason=reason,
            question=question,
        )
        output = ClarifyAgentOutput(question=clarify_input.question, clarify_count=previous + 1)
        writer({"type": "token", "delta": output.question})
        return {
            "draft_answer": output.question,
            "final_answer": output.question,
            "finish_reason": "completed",
            "clarify": {
                "need": True,
                "question": output.question,
                "count": output.clarify_count,
                "reason": clarify_input.reason,
                "forRoute": intent.get("clarifyForRoute"),
            },
            "sub_agent": {"name": AgentName.CLARIFY.value, "status": output.status, "steps": 1, "deniedTools": []},
        }

    async def handoff(self, state: AgentState) -> dict[str, Any]:
        writer = get_stream_writer()
        max_chars = self._reply_max_chars(state)
        raw = state.get("handoff") if isinstance(state.get("handoff"), dict) else {}
        payload_dict = self._handoff_payload(
            str(raw.get("reasonCode") or HandoffReasonCode.LOW_CONFIDENCE.value),
            str(raw.get("reason") or "转人工处理"),
        )
        if raw.get("message"):
            payload_dict["message"] = str(raw["message"])
        if isinstance(raw.get("contact"), dict):
            payload_dict["contact"] = {**payload_dict["contact"], **raw["contact"]}
        handoff_input = HandoffAgentInput(
            request_id=str(state.get("request_id") or ""),
            conversation_id=str(state.get("conversation_id") or ""),
            user_id=str(state.get("user_id") or ""),
            message=str(state.get("user_message") or ""),
            route="handoff",
            reason_code=payload_dict["reasonCode"],
            reason=payload_dict["reason"],
        )
        output = HandoffAgentOutput(payload=HandoffPayload.model_validate(payload_dict))
        payload = output.payload.model_dump()
        message = str(payload.get("message") or "")[:max_chars]
        payload["message"] = message
        logger.info(
            "handoff emitted requestId=%s reasonCode=%s reason=%s",
            handoff_input.request_id,
            payload.get("reasonCode"),
            handoff_input.reason,
        )
        writer({"type": "handoff", **payload})
        writer({"type": "token", "delta": message})
        return {
            "handoff": payload,
            "draft_answer": message,
            "final_answer": message,
            "finish_reason": "handoff",
            "sub_agent": {"name": AgentName.HANDOFF.value, "status": output.status, "steps": 1, "deniedTools": []},
        }

    # ---------- Composer ----------
    @staticmethod
    def _format_order_context(order_result: dict[str, Any]) -> tuple[str, str]:
        order = order_result.get("order") or {}
        logistics = order_result.get("logistics") or {}
        url = str(order_result.get("orderUrl") or "")
        order_no = str(order_result.get("orderNo") or order.get("orderNo") or "")
        status_code = str(order.get("status") or "")
        status_label = ORDER_STATUS_LABELS.get(status_code, status_code)
        lines = [f"订单号：{order_no}", f"订单状态：{status_label}（{status_code}）"]
        if order.get("payAmount"):
            lines.append(f"实付金额：¥{order.get('payAmount')}")
        items = order.get("items")
        if isinstance(items, list) and items:
            goods = "、".join(
                f"{item.get('productName', '')}（{item.get('skuName', '')}）×{item.get('quantity', 0)}"
                for item in items
                if isinstance(item, dict)
            )
            if goods:
                lines.append(f"商品明细：{goods}")
        carrier = logistics.get("carrier") or order.get("carrier")
        tracking_no = logistics.get("trackingNo") or order.get("trackingNo")
        if carrier:
            lines.append(f"承运商：{carrier}")
        if tracking_no:
            lines.append(f"快递单号：{tracking_no}")
        traces = logistics.get("traces")
        if isinstance(traces, list) and traces:
            latest = traces[0] if isinstance(traces[0], dict) else {}
            trace_time = AgentNodes._short_time(latest.get("traceTime"))
            trace_desc = latest.get("description") or ""
            location = latest.get("location") or ""
            lines.append(f"最新物流轨迹：{trace_time} {trace_desc}" + (f"（{location}）" if location else ""))
            if len(traces) > 1 and isinstance(traces[1], dict):
                previous = traces[1]
                previous_time = AgentNodes._short_time(previous.get("traceTime"))
                lines.append(f"上一条轨迹：{previous_time} {previous.get('description') or ''}")
        elif status_code == "DELIVERED":
            lines.append("最新物流状态：已签收")
        elif not carrier:
            lines.append("物流状态：暂无物流轨迹")
        if url:
            lines.append(f"订单链接：{url}")
        return "\n".join(lines), url

    def _format_order_list_reply(self, order_result: dict[str, Any], max_chars: int) -> str:
        orders = [order for order in (order_result.get("orders") or []) if isinstance(order, dict)]
        total = order_result.get("total")
        if not isinstance(total, int):
            total = len(orders)
        lines = [f"您目前总共有 {total} 个订单："]
        for index, order in enumerate(orders, 1):
            order_no = str(order.get("orderNo") or "")
            status_code = str(order.get("status") or "")
            status_label = ORDER_STATUS_LABELS.get(status_code, status_code)
            url = order_url(self._settings, order_no) if order_no else ""
            parts = [f"{index}. {order_no}｜{status_label}"]
            if order.get("payAmount"):
                parts.append(f"¥{order.get('payAmount')}")
            if url:
                parts.append(url)
            line = "｜".join(parts)
            if len("\n".join([*lines, line])) > max_chars:
                break
            lines.append(line)
        return "\n".join(lines)

    @staticmethod
    def _stock_note(cards: list[Any], used: str = "") -> str:
        parts: list[str] = []
        for card in cards:
            if not isinstance(card, dict):
                continue
            skus = card.get("skus") if isinstance(card.get("skus"), list) else []
            for sku in skus:
                if not isinstance(sku, dict):
                    continue
                name = str(sku.get("skuName") or card.get("name") or "")
                status = str(sku.get("stockStatus") or "")
                if status == "OUT_OF_STOCK" and ("缺货" not in used or (name and name not in used)):
                    parts.append(f"{name}缺货")
                elif status == "LOW_STOCK" and ("库存紧张" not in used or (name and name not in used)):
                    parts.append(f"{name}库存紧张")
        unique = list(dict.fromkeys(parts))
        return "；".join(unique) + "。" if unique else ""

    @staticmethod
    def _format_product_context(product_result: dict[str, Any]) -> tuple[str, str]:
        cards = [card for card in (product_result.get("cards") or []) if isinstance(card, dict)]
        mode = str(product_result.get("mode") or "product")
        url = str(product_result.get("productUrl") or (cards[0].get("productUrl") if cards else "") or "")
        catalog = str(product_result.get("catalogUrl") or "")
        label = "推荐依据" if mode == "recommend" else "查询关键词"
        lines = [f"{label}：{product_result.get('keyword') or ''}"]
        for card in cards:
            sku_texts: list[str] = []
            for sku in card.get("skus") or []:
                if not isinstance(sku, dict):
                    continue
                stock_code = str(sku.get("stockStatus") or "")
                stock = STOCK_STATUS_LABELS.get(stock_code, stock_code)
                sku_texts.append(f"{sku.get('skuName', '')} ¥{sku.get('price', '')}（{stock}）")
            min_price = str(card.get("minPrice") or "")
            max_price = str(card.get("maxPrice") or "")
            price_text = f"¥{min_price}"
            if max_price and max_price != min_price:
                price_text += f"~¥{max_price}"
            lines.append(
                f"商品：{card.get('name', '')}；品类：{card.get('category') or '-'}；价格：{price_text}；"
                f"规格：{'、'.join(sku_texts)}"
            )
        if mode == "recommend" and catalog:
            lines.append("如需查看更多品类，由系统在末尾统一展示入口；正文只介绍推荐商品，不要输出任何网址或链接。")
        elif url:
            lines.append(f"商品链接：{url}")
        return "\n".join(lines), url

    def _emit_required_link(
        self,
        writer: Any,
        emitted: list[str],
        required_url: str,
        suffix: str,
        max_chars: int,
    ) -> None:
        if not required_url:
            return
        used = "".join(emitted)
        if required_url in used:
            return
        remaining = max_chars - len(used)
        if remaining <= 0:
            return
        if suffix and len(suffix) <= remaining:
            writer({"type": "token", "delta": suffix})
            emitted.append(suffix)
            return
        piece = required_url[:remaining]
        if piece:
            writer({"type": "token", "delta": piece})
            emitted.append(piece)

    @staticmethod
    def _strip_generated_links(text: str) -> str:
        """推荐回答仅保留系统追加的「全部商品」总览链接，移除模型自行编造的链接。"""
        cleaned = re.sub(r"\[([^\]]+)\]\(https?://[^)]+\)", r"\1", text or "")
        cleaned = re.sub(r"https?://[^\s<>\"'）】。，！？]+", "", cleaned)
        cleaned = re.sub(r"[ \t]+([，。！？；：])", r"\1", cleaned)
        cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        cleaned = re.sub(r"(?:点击|戳|点这里|查看入口)[^\n]{0,12}[：:]?\s*$", "", cleaned)
        return cleaned.strip()

    @staticmethod
    def _strip_dangling_labels(text: str) -> str:
        """清理模型残留的“查看全部商品：/想了解更多”等空标签，避免与系统追加链接重复。"""
        cleaned = text or ""
        cleaned = re.sub(r"(?:想了解更多|如需了解更多|了解更多)[^\n]*$", "", cleaned)
        cleaned = re.sub(r"\n?[👉➡️➡]+\s*(?:点击|戳这里|查看)?[^\n]*$", "", cleaned)
        cleaned = re.sub(r"\n?[👉➡️➡]+\s*$", "", cleaned)
        cleaned = re.sub(
            r"(?:查看全部商品|商品详情|订单详情|点击查看|查看详情|点击这里)[：:]?\s*$", "", cleaned
        )
        cleaned = re.sub(r"\n{2,}", "\n", cleaned)
        return re.sub(r"[：:👉➡️➡\s]+$", "", cleaned.strip())

    @staticmethod
    def _allowed_price_set(product_cards: list[Any], extra_text: str = "") -> set[str]:
        prices: set[str] = set()
        corpus = json.dumps(product_cards, ensure_ascii=False) + "\n" + (extra_text or "")
        for raw in re.findall(r"(?<![\d.])(\d{1,6}(?:\.\d{1,2})?)(?![\d.])", corpus):
            try:
                prices.add(f"{float(raw):.2f}")
            except ValueError:
                continue
        return prices

    @classmethod
    def _validate_buffered_answer(
        cls,
        *,
        route: str,
        text: str,
        product_cards: list[Any],
        business_context: str | None,
        citations: list[Any],
        user_message: str,
    ) -> tuple[str, str | None]:
        """缓存路由（订单/商品/推荐/售后）发送前的接地与越权校验，避免编造与承诺。"""
        content = (text or "").strip()
        if not content:
            return content, None
        if FABRICATED_ACTION_RE.search(content):
            return content, "fabricated_action"
        if route in ("product", "recommend"):
            corpus_for_claims = (
                json.dumps(product_cards, ensure_ascii=False)
                + "\n"
                + (business_context or "")
                + "\n"
                + json.dumps(citations, ensure_ascii=False)
                + "\n"
                + (user_message or "")
            )
            for match in UNGROUNDED_FEATURE_RE.finditer(content):
                phrase = match.group(0)
                if phrase not in corpus_for_claims:
                    return content, "ungrounded_feature"
        if route in ("product", "recommend"):
            corpus = (
                json.dumps(product_cards, ensure_ascii=False)
                + "\n"
                + (business_context or "")
                + "\n"
                + json.dumps(citations, ensure_ascii=False)
                + "\n"
                + (user_message or "")
            )
            allowed_prices = cls._allowed_price_set(product_cards, business_context or "")
            price_patterns = (
                r"[¥￥]\s*(\d{1,6}(?:\.\d{1,2})?)",
                r"(\d{1,6}(?:\.\d{1,2})?)\s*元",
            )
            for pattern in price_patterns:
                for raw in re.findall(pattern, content):
                    try:
                        normalized = f"{float(raw):.2f}"
                    except ValueError:
                        continue
                    if normalized not in allowed_prices:
                        return content, "fabricated_price"
            allowed_corpus = corpus.lower()
            for token in re.findall(r"[A-Za-z]{1,6}\d{1,4}", content):
                if token.lower() not in allowed_corpus:
                    return content, "fabricated_product"
        return content, None

    @staticmethod
    def _grounded_product_reply(route: str, product_cards: list[Any], max_chars: int = 300) -> str:
        lines = ["为你挑选了以下在售商品：" if route == "recommend" else "为你找到了以下商品："]
        for card in product_cards[:3]:
            if not isinstance(card, dict):
                continue
            name = str(card.get("name") or "").strip()
            if not name:
                continue
            min_price = str(card.get("minPrice") or "")
            max_price = str(card.get("maxPrice") or "")
            price = f"¥{min_price}"
            if max_price and max_price != min_price:
                price += f"~¥{max_price}"
            skus = card.get("skus") if isinstance(card.get("skus"), list) else []
            stock_notes: list[str] = []
            for sku in skus:
                if not isinstance(sku, dict):
                    continue
                status = str(sku.get("stockStatus") or "")
                sku_name = str(sku.get("skuName") or "")
                if status == "OUT_OF_STOCK":
                    stock_notes.append(f"{sku_name}缺货")
                elif status == "LOW_STOCK":
                    stock_notes.append(f"{sku_name}库存紧张")
            stock_text = f"（{'；'.join(dict.fromkeys(stock_notes))}）" if stock_notes else ""
            lines.append(f"- {name}：{price} {stock_text}".rstrip())
        reply = "\n".join(lines)
        if len(reply) > max_chars:
            reply = reply[:max_chars].rstrip()
        return reply

    @classmethod
    def _buffered_fallback(
        cls, route: str, product_cards: list[Any], violation: str, max_chars: int
    ) -> str:
        if route in ("product", "recommend") and product_cards:
            return cls._grounded_product_reply(route, product_cards, max_chars)
        if route == "after_sale":
            return AFTER_SALE_SAFE_REPLY[:max_chars]
        if route == "order":
            return ORDER_SAFE_REPLY[:max_chars]
        return FALLBACK_REPLY[:max_chars]

    @staticmethod
    def _format_recommend_no_match(product_result: dict[str, Any], max_chars: int) -> str:
        keyword = str(product_result.get("keyword") or "").strip()
        categories = [str(item) for item in (product_result.get("availableCategories") or []) if str(item).strip()]
        examples = [str(item) for item in (product_result.get("availableExamples") or []) if str(item).strip()]
        if keyword:
            lines = [f"抱歉呀，商城里暂时没有「{keyword}」相关的在售商品～"]
        else:
            lines = ["抱歉呀，暂时没有找到符合你需求的在售商品～"]
        if categories:
            lines.append(f"目前在售的类目有：{'、'.join(categories)}。")
        if examples:
            lines.append(f"比如：{'、'.join(examples[:4])}。")
        catalog = str(product_result.get("catalogUrl") or "").strip()
        if catalog:
            lines.append(f"查看全部商品：{catalog}")
        lines.append("你可以换个关键词或告诉我你的预算/用途，我再帮你挑挑看 😊")
        return ("\n".join(lines))[:max_chars]

    @staticmethod
    def _plain_value(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            return f"{float(text):g}"
        except ValueError:
            return text

    @classmethod
    def _activity_rule_text(cls, item: dict[str, Any]) -> str:
        rule = item.get("rule") if isinstance(item.get("rule"), dict) else {}
        type_code = str(item.get("type") or "")
        suffix = "（指定商品）" if item.get("scope") == "PRODUCT" and item.get("productIds") else ""
        if type_code == "FULL_REDUCTION":
            threshold = cls._plain_value(rule.get("thresholdAmount"))
            discount = cls._plain_value(rule.get("discountAmount"))
            return f"满 {threshold} 元减 {discount} 元{suffix}"
        if type_code == "FREE_SHIPPING":
            threshold = cls._plain_value(rule.get("thresholdAmount"))
            return f"满 {threshold} 元包邮{suffix}"
        if type_code == "LIMITED_DISCOUNT":
            rate = rule.get("discountRate")
            price = rule.get("discountPrice")
            if rate:
                discount_text = f"限时 {cls._plain_value(float(str(rate)) * 10)} 折"
                if rule.get("maxDiscount"):
                    discount_text += f"（最高减 {cls._plain_value(rule.get('maxDiscount'))} 元）"
                return f"{discount_text}{suffix}"
            if price:
                return f"限时价 {cls._plain_value(price)} 元{suffix}"
        return suffix

    @staticmethod
    def _match_ended_activity(message: str, recent_ended: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not message:
            return None
        generic = ("活动", "满减", "限时", "折扣", "全场", "包邮", "优惠")
        for item in recent_ended:
            title = str(item.get("title") or "")
            if not title:
                continue
            if title in message:
                return item
            core = title
            for word in generic:
                core = core.replace(word, "")
            if core and core in message:
                return item
        return None

    def _format_activity_reply(self, activity_result: dict[str, Any], message: str, max_chars: int) -> str:
        activities = [item for item in (activity_result.get("activities") or []) if isinstance(item, dict)]
        recent_ended = [item for item in (activity_result.get("recentEnded") or []) if isinstance(item, dict)]
        quote = activity_result.get("quote") if isinstance(activity_result.get("quote"), dict) else None
        amount = str(activity_result.get("amount") or "").strip()
        lines: list[str] = []
        ended_match = self._match_ended_activity(message, recent_ended)
        if ended_match is not None:
            end_at = self._short_time(ended_match.get("endAt"))
            lines.append(
                f"「{ended_match.get('title') or ended_match.get('activityNo')}」活动已于 {end_at} 结束啦～"
            )
        if quote:
            quoted_amount = str(quote.get("amount") or amount or "").strip()
            best = quote.get("best") if isinstance(quote.get("best"), dict) else None
            nearest = quote.get("nearest") if isinstance(quote.get("nearest"), dict) else None
            prefix = f"按 ¥{quoted_amount} 计算，" if quoted_amount else ""
            if best:
                summary = best.get("summary") or ""
                summary_text = f"：{summary}" if summary else ""
                lines.append(
                    f"{prefix}可享「{best.get('title') or best.get('activityNo')}」{summary_text}，"
                    f"预计优惠 ¥{best.get('estimatedDiscount')}。"
                )
                if nearest and self._plain_value(nearest.get("gapToThreshold")) not in ("", "0"):
                    lines.append(
                        f"另外「{nearest.get('title') or nearest.get('activityNo')}」"
                        f"（{nearest.get('summary') or ''}）还差 ¥{nearest.get('gapToThreshold')} 可达门槛哦～"
                    )
            elif nearest:
                lines.append(
                    f"{prefix}暂时还没达到活动门槛，最接近的是「{nearest.get('title') or nearest.get('activityNo')}」"
                    f"（{nearest.get('summary') or ''}），还差 ¥{nearest.get('gapToThreshold')} 哦～"
                )
            else:
                lines.append(f"{prefix}当前暂无适用的进行中活动哦～")
        elif activities:
            lines.append(f"当前有 {len(activities)} 个进行中的活动：")
            for index, item in enumerate(activities, 1):
                end_at = self._short_time(item.get("endAt"))
                line = f"{index}. {item.get('title') or item.get('activityNo')}：{self._activity_rule_text(item)}"
                if end_at:
                    line += f"（至 {end_at[5:16]}）"
                if len("\n".join([*lines, line])) > max_chars - 25:
                    break
                lines.append(line)
            if len("\n".join(lines)) + len(ACTIVITY_CLARIFY_HINT) + 1 <= max_chars:
                lines.append(ACTIVITY_CLARIFY_HINT)
        elif ended_match is None:
            lines.append(ACTIVITY_EMPTY_REPLY)
        return ("\n".join(lines) or ACTIVITY_EMPTY_REPLY)[:max_chars]

    async def composer(self, state: AgentState) -> dict[str, Any]:
        writer = get_stream_writer()
        max_chars = self._reply_max_chars(state)
        intent = state.get("intent") or {}
        route = intent.get("route") or "chitchat"
        citations = state.get("citations") or []
        retrieval_decision = state.get("retrieval_decision") or {}
        direct_knowledge = route == "knowledge" and retrieval_decision.get("need", True) is False
        need_knowledge_retrieval = route == "knowledge" and not direct_knowledge
        prompt_route = "chitchat" if direct_knowledge else route
        business_context: str | None = None
        required_url = ""
        link_suffix = ""
        product_cards: list[Any] = []

        if route == "abort":
            return self._static_result(writer, REFUSAL_OUT_OF_SCOPE, finish_reason="refused", max_chars=max_chars)
        if route == "order":
            order_result = state.get("order_result") or {}
            status = str(order_result.get("status") or "")
            if status == "unavailable":
                text = ORDER_TOOL_UNAVAILABLE_REPLY
                url = str(order_result.get("orderUrl") or "")
                if url:
                    text = f"{text} 也可以直接查看订单详情：{url}"
                return self._static_result(
                    writer,
                    text,
                    finish_reason="degraded",
                    max_chars=max_chars,
                    degrade_reason="tool_unavailable",
                )
            if status == "list":
                orders = order_result.get("orders") or []
                if not orders:
                    return self._static_result(
                        writer, ORDER_EMPTY_REPLY, finish_reason="completed", max_chars=max_chars
                    )
                reply = self._format_order_list_reply(order_result, max_chars)
                return self._static_result(writer, reply, finish_reason="completed", max_chars=max_chars)
            elif status == "found":
                business_context, required_url = self._format_order_context(order_result)
                link_suffix = f"\n订单详情：{required_url}" if required_url else ""
            else:
                return self._static_result(
                    writer, ORDER_NOT_FOUND_REPLY, finish_reason="completed", max_chars=max_chars
                )
        elif route == "product":
            product_result = state.get("product_result") or {}
            status = str(product_result.get("status") or "")
            if status == "unavailable":
                return self._static_result(
                    writer,
                    PRODUCT_TOOL_UNAVAILABLE_REPLY,
                    finish_reason="degraded",
                    max_chars=max_chars,
                    degrade_reason="tool_unavailable",
                )
            if status == "no_keyword":
                return self._static_result(
                    writer, PRODUCT_CLARIFY_REPLY, finish_reason="completed", max_chars=max_chars
                )
            if status != "found":
                return self._static_result(
                    writer, PRODUCT_NOT_FOUND_REPLY, finish_reason="completed", max_chars=max_chars
                )
            product_cards = list(product_result.get("cards") or [])
            business_context, required_url = self._format_product_context(product_result)
            link_suffix = f"\n商品详情：{required_url}" if required_url else ""
        elif route == "activity":
            activity_result = state.get("activity_result") or {}
            status = str(activity_result.get("status") or "")
            if status == "unavailable":
                return self._static_result(
                    writer,
                    ACTIVITY_TOOL_UNAVAILABLE_REPLY,
                    finish_reason="degraded",
                    max_chars=max_chars,
                    degrade_reason="tool_unavailable",
                )
            reply = self._format_activity_reply(activity_result, state.get("user_message") or "", max_chars)
            return self._static_result(writer, reply, finish_reason="completed", max_chars=max_chars)
        elif route == "recommend":
            product_result = state.get("product_result") or {}
            status = str(product_result.get("status") or "")
            if status == "unavailable":
                return self._static_result(
                    writer,
                    RECOMMEND_UNAVAILABLE_REPLY,
                    finish_reason="degraded",
                    max_chars=max_chars,
                    degrade_reason="tool_unavailable",
                )
            if status == "no_match":
                return self._static_result(
                    writer,
                    self._format_recommend_no_match(product_result, max_chars),
                    finish_reason="completed",
                    max_chars=max_chars,
                )
            if status != "found":
                return self._static_result(
                    writer, RECOMMEND_EMPTY_REPLY, finish_reason="completed", max_chars=max_chars
                )
            product_cards = list(product_result.get("cards") or [])
            business_context, _ = self._format_product_context(product_result)
            required_url = str(product_result.get("catalogUrl") or catalog_url(self._settings))
            link_suffix = f"\n查看全部商品：{required_url}" if required_url else ""
        elif route == "after_sale":
            after_sale = state.get("after_sale_result") or {}
            status = str(after_sale.get("status") or "")
            if status == "unavailable":
                return self._static_result(
                    writer,
                    AFTER_SALE_UNAVAILABLE_REPLY,
                    finish_reason="degraded",
                    max_chars=max_chars,
                    degrade_reason="tool_unavailable",
                )
            if status != "completed":
                # 需人工/无政策依据时由 Handoff 节点收敛，这里不自行编造
                return self._static_result(
                    writer, REFUSAL_NO_EVIDENCE, finish_reason="refused", max_chars=max_chars
                )
            if not citations:
                return self._static_result(
                    writer, REFUSAL_NO_EVIDENCE, finish_reason="refused", max_chars=max_chars
                )
            order_facts = str(after_sale.get("order_facts") or "").strip()
            required_url = str(after_sale.get("after_sale_url") or "").strip()
            context_parts: list[str] = []
            if order_facts:
                context_parts.append(order_facts)
            elif after_sale.get("orderNotFound"):
                context_parts.append("用户提供的订单号未查到本人订单，请提示核对订单号后再试。")
            elif after_sale.get("missing_order_no"):
                context_parts.append("用户暂未提供订单号；请先依据售后政策给出流程指引，并提示如需核对具体订单可提供订单号。")
            business_context = "\n".join(context_parts) or None
            link_suffix = f"\n订单详情：{required_url}" if required_url else ""
        if need_knowledge_retrieval:
            retrieval = state.get("retrieval") or {}
            if retrieval.get("error") and retrieval.get("error") != "retriever_unavailable":
                return self._static_result(
                    writer,
                    REPLY_KB_UNAVAILABLE,
                    finish_reason="degraded",
                    max_chars=max_chars,
                    degrade_reason="kb_retrieval_failed",
                )
            if not citations:
                return self._static_result(
                    writer, REFUSAL_NO_EVIDENCE, finish_reason="refused", max_chars=max_chars
                )

        use_citations = need_knowledge_retrieval or route == "after_sale"
        prompt_memories = list(state.get("long_memories") or [])
        if route in ("product", "recommend"):
            # 商品/导购答案已由本轮检索词确定，不注入“不喜欢”类负向偏好，避免与用户当前明确需求冲突
            prompt_memories = [
                item
                for item in prompt_memories
                if not NEGATIVE_PREFERENCE_RE.search(str((item or {}).get("content") or ""))
            ]
        messages = build_chat_messages(
            build_system_prompt(
                max_chars,
                route=prompt_route,
                citations=citations if use_citations else [],
                business_context=business_context,
                now_text=datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S"),
                short_memory_text=self._short_memory_prompt(state.get("short_memory") or {}),
                long_memories=prompt_memories,
            ),
            state.get("history") or [],
            state.get("user_message", ""),
        )
        drafts: list[str] = []
        emitted: list[str] = []
        reserve = ""
        if required_url and link_suffix:
            reserve += link_suffix
        if route in ("product", "recommend") and product_cards:
            reserve_stock = self._stock_note(product_cards, "")
            if reserve_stock:
                reserve += "\n" + reserve_stock
        if reserve and len(reserve) <= max_chars:
            budget = max(0, max_chars - len(reserve))
        else:
            budget = max_chars
        citation_pending = ""
        emoji_pending = ""
        # 订单/商品/推荐/售后先缓存生成，完成接地与越权校验后再发送，避免编造内容已流式发出无法撤回
        stream_immediately = route not in ("order", "product", "recommend", "after_sale")
        strip_citations = route in ("order", "product", "recommend") or direct_knowledge
        try:
            async for raw_delta in self._llm.stream_chat(messages):
                if not raw_delta:
                    continue
                if strip_citations:
                    citation_pending += raw_delta
                    delta = re.sub(r"\[\d+\]", "", citation_pending)
                    marker = re.search(r"\[(?:\d*)$", delta)
                    if marker:
                        citation_pending = delta[marker.start() :]
                        delta = delta[: marker.start()]
                    else:
                        citation_pending = ""
                else:
                    delta = raw_delta
                if not delta:
                    continue
                delta, emoji_pending = _consume_emoji_delta(emoji_pending, delta)
                if not delta:
                    continue
                drafts.append(delta)
                if stream_immediately and budget > 0:
                    piece = delta[:budget]
                    if piece:
                        writer({"type": "token", "delta": piece})
                        emitted.append(piece)
                        budget -= len(piece)
            emoji_tail = sanitize_emoji_text(emoji_pending)
            if emoji_tail:
                drafts.append(emoji_tail)
                if stream_immediately and budget > 0:
                    piece = emoji_tail[:budget]
                    if piece:
                        writer({"type": "token", "delta": piece})
                        emitted.append(piece)
                        budget -= len(piece)
        except LlmError as exc:
            if exc.code == "LLM_QUOTA_EXCEEDED":
                raise
            if emitted:
                self._emit_required_link(writer, emitted, required_url, link_suffix, max_chars)
                self._emit_product_cards(writer, route, product_cards)
                return self._composer_result(drafts, emitted, degraded=True, reason="llm_upstream_error")
            fallback = FALLBACK_REPLY[:max_chars]
            writer({"type": "token", "delta": fallback})
            emitted = [fallback]
            self._emit_required_link(writer, emitted, required_url, link_suffix, max_chars)
            self._emit_product_cards(writer, route, product_cards)
            return self._composer_result([], emitted, degraded=True, reason="llm_upstream_error")
        except Exception:  # noqa: BLE001
            logger.exception("composer failed requestId=%s", state.get("request_id"))
            if emitted:
                self._emit_required_link(writer, emitted, required_url, link_suffix, max_chars)
                self._emit_product_cards(writer, route, product_cards)
                return self._composer_result(drafts, emitted, degraded=True, reason="llm_internal_error")
            fallback = FALLBACK_REPLY[:max_chars]
            writer({"type": "token", "delta": fallback})
            emitted = [fallback]
            self._emit_required_link(writer, emitted, required_url, link_suffix, max_chars)
            self._emit_product_cards(writer, route, product_cards)
            return self._composer_result([], emitted, degraded=True, reason="llm_internal_error")

        if not stream_immediately:
            full_text = "".join(drafts)
            if route in ("product", "recommend"):
                full_text = self._strip_generated_links(full_text)
            full_text = self._strip_dangling_labels(full_text)
            validated, violation = self._validate_buffered_answer(
                route=route,
                text=full_text,
                product_cards=product_cards,
                business_context=business_context,
                citations=citations,
                user_message=str(state.get("user_message") or ""),
            )
            if violation:
                logger.warning(
                    "composer grounding fallback requestId=%s route=%s violation=%s",
                    state.get("request_id"),
                    route,
                    violation,
                )
                validated = self._buffered_fallback(route, product_cards, violation, max_chars)
                drafts = [validated]
            if not validated:
                validated = (
                    "为你挑选了以下在售商品，可以先看看哦～"
                    if route == "recommend"
                    else FALLBACK_REPLY
                )
            piece = validated[:budget] if budget > 0 else ""
            if piece:
                writer({"type": "token", "delta": piece})
                emitted.append(piece)
        if route in ("product", "recommend") and product_cards:
            used = "".join(emitted)
            note = self._stock_note(product_cards, used)
            if note:
                addition = ("" if not used or used.endswith("\n") else "\n") + note
                if len(used) + len(addition) <= max_chars:
                    writer({"type": "token", "delta": addition})
                    emitted.append(addition)
        self._emit_required_link(writer, emitted, required_url, link_suffix, max_chars)
        # 商品卡片在推荐正文/系统链接之后发送，保证用户先看到回答再看到商品卡片
        self._emit_product_cards(writer, route, product_cards)
        prior_degraded = bool(state.get("degraded"))
        return self._composer_result(
            drafts, emitted, degraded=prior_degraded, reason="tool_unavailable" if prior_degraded else None
        )

    @staticmethod
    def _emit_product_cards(writer: Any, route: str, product_cards: list[Any]) -> None:
        if route in ("product", "recommend") and product_cards:
            writer({"type": "product_card", "products": product_cards})

    @staticmethod
    def _short_memory_prompt(short_state: dict[str, Any]) -> str:
        if not isinstance(short_state, dict) or not short_state:
            return ""
        parts: list[str] = []
        summary = str(short_state.get("summary") or "").strip()
        if summary:
            parts.append(f"会话滚动摘要：\n{summary}")
        slots = short_state.get("slots") if isinstance(short_state.get("slots"), dict) else {}
        if slots:
            slot_text = "，".join(f"{key}={value}" for key, value in slots.items() if value not in (None, ""))
            if slot_text:
                parts.append(f"已确认槽位：{slot_text}")
        task_state = short_state.get("taskState") if isinstance(short_state.get("taskState"), dict) else {}
        if task_state.get("lastRoute"):
            parts.append(f"最近任务：{task_state.get('lastRoute')}")
        tool_summary = str(short_state.get("toolSummary") or "").strip()
        if tool_summary:
            parts.append(f"最近工具结果摘要：{tool_summary}")
        return "\n".join(parts)

    def _static_result(
        self,
        writer: Any,
        text: str,
        *,
        finish_reason: str,
        max_chars: int,
        degrade_reason: str | None = None,
    ) -> dict[str, Any]:
        reply = text[:max_chars]
        writer({"type": "token", "delta": reply})
        result: dict[str, Any] = {
            "draft_answer": reply,
            "final_answer": reply,
            "finish_reason": finish_reason,
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }
        if degrade_reason:
            result["degraded"] = True
            result["degrade_reasons"] = [degrade_reason]
        return result

    def _composer_result(
        self,
        drafts: list[str],
        emitted: list[str],
        *,
        degraded: bool,
        reason: str | None,
    ) -> dict[str, Any]:
        usage = self._llm.usage()
        result: dict[str, Any] = {
            "draft_answer": "".join(drafts),
            "usage": {
                "prompt_tokens": usage.prompt_tokens,
                "completion_tokens": usage.completion_tokens,
                "total_tokens": usage.total_tokens,
            },
            "final_answer": "".join(emitted),
            "finish_reason": "degraded" if degraded else "completed",
        }
        if degraded:
            result["degraded"] = True
            result["degrade_reasons"] = [reason or "degraded"]
        return result

    # ---------- OutputGuard ----------
    async def output_guard(self, state: AgentState) -> dict[str, Any]:
        max_chars = self._reply_max_chars(state)
        draft = sanitize_emoji_text(state.get("draft_answer") or "")
        final = sanitize_emoji_text(state.get("final_answer") or "")
        finish_reason = state.get("finish_reason") or "completed"
        citations = state.get("citations") or []
        route = str((state.get("intent") or {}).get("route") or "knowledge")
        action = "allow"
        reason: str | None = None

        truncated = len(draft) > max_chars or len(final) > max_chars
        if len(final) > max_chars:
            final = final[:max_chars]
        if any(marker in final for marker in PROMPT_LEAK_MARKERS):
            action, reason, finish_reason = "refused", "prompt_leak", "refused"
            final = REFUSAL_OUT_OF_SCOPE[:max_chars]
        elif (
            finish_reason == "completed"
            and route not in ("order", "product", "activity", "clarify", "handoff")
            and not citations
            and has_policy_claim(final)
        ):
            # 政策类断言没有任何引用：拒答兜底（订单/商品/活动事实来自业务工具，不适用该规则）
            action, reason, finish_reason = "refused", "policy_without_citation", "refused"
            final = REFUSAL_NO_EVIDENCE[:max_chars]
        elif not final and finish_reason == "completed":
            final = "抱歉，我暂时没有生成有效回复，请稍后再试。"
            action, reason = "rewritten", "empty_reply"

        return {
            "final_answer": final,
            "finish_reason": finish_reason,
            "output_guard": {"passed": action == "allow", "action": action, "reason": reason, "truncated": truncated},
        }
