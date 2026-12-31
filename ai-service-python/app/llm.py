from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass

from openai import AsyncOpenAI

from app.config import Settings


@dataclass
class LlmUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class LlmError(Exception):
    """模型调用异常，code 对齐 common-conventions.md 错误码。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class LlmClient(ABC):
    @abstractmethod
    def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        """流式返回增量文本。"""

    @abstractmethod
    def usage(self) -> LlmUsage:
        """最近一次调用的 token 用量。"""


class DashScopeClient(LlmClient):
    """DashScope OpenAI 兼容模式流式客户端。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = AsyncOpenAI(
            api_key=settings.llm_api_key or "not-configured",
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout_seconds,
            max_retries=0,
        )
        # 每个请求任务独立保存用量，避免多用户并发时互相覆盖
        self._usage_var: ContextVar[LlmUsage | None] = ContextVar(f"llm_usage_{id(self)}", default=None)

    def usage(self) -> LlmUsage:
        return self._usage_var.get() or LlmUsage()

    async def stream_chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> AsyncIterator[str]:
        self._usage_var.set(LlmUsage())
        try:
            stream = await self._client.chat.completions.create(
                model=self._settings.llm_model,
                messages=messages,  # type: ignore[arg-type]
                temperature=self._settings.llm_temperature if temperature is None else temperature,
                max_tokens=self._settings.llm_max_tokens if max_tokens is None else max_tokens,
                stream=True,
                stream_options={"include_usage": True},
            )
            async for chunk in stream:
                if getattr(chunk, "usage", None):
                    usage = chunk.usage
                    self._usage_var.set(
                        LlmUsage(
                            prompt_tokens=usage.prompt_tokens or 0,
                            completion_tokens=usage.completion_tokens or 0,
                            total_tokens=usage.total_tokens or 0,
                        )
                    )
                if chunk.choices:
                    delta = chunk.choices[0].delta.content
                    if delta:
                        yield delta
        except LlmError:
            raise
        except Exception as exc:  # noqa: BLE001 - 统一映射为业务错误码
            raise self._map_error(exc) from exc

    @staticmethod
    def _map_error(exc: Exception) -> LlmError:
        text = str(exc).lower()
        status = getattr(exc, "status_code", None)
        if status == 429 or "insufficient_quota" in text or "quota" in text or "free tier" in text:
            return LlmError("LLM_QUOTA_EXCEEDED", "模型配额已用尽")
        if status in (401, 403):
            return LlmError("LLM_QUOTA_EXCEEDED", "模型鉴权失败或配额不足")
        if "timeout" in text or exc.__class__.__name__ in ("APITimeoutError", "TimeoutError"):
            return LlmError("LLM_UPSTREAM_ERROR", "模型响应超时")
        return LlmError("LLM_UPSTREAM_ERROR", "模型服务暂时不可用")
