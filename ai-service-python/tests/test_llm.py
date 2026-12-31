import asyncio
from types import SimpleNamespace

from app.config import Settings
from app.llm import DashScopeClient


class _FakeStream:
    def __init__(self, tokens: list[str], usage: tuple[int, int, int]) -> None:
        self._tokens = tokens
        self._usage = usage

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        for token in self._tokens:
            await asyncio.sleep(0.01)
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=token))], usage=None)
        prompt, completion, total = self._usage
        yield SimpleNamespace(
            choices=[],
            usage=SimpleNamespace(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total),
        )


class _FakeCompletions:
    async def create(self, **kwargs):
        messages = kwargs["messages"]
        user_text = messages[-1]["content"]
        if "user-a" in user_text:
            return _FakeStream(["A1", "A2"], (101, 11, 112))
        return _FakeStream(["B1", "B2", "B3"], (202, 22, 224))


class _FakeOpenAI:
    def __init__(self) -> None:
        self.chat = SimpleNamespace(completions=_FakeCompletions())


async def test_shared_client_usage_is_isolated_between_concurrent_requests():
    client = DashScopeClient(Settings(llm_api_key="test"))
    client._client = _FakeOpenAI()  # type: ignore[assignment]

    async def run(message: str) -> tuple[str, tuple[int, int, int]]:
        chunks = []
        async for delta in client.stream_chat([{"role": "user", "content": message}]):
            chunks.append(delta)
        usage = client.usage()
        return "".join(chunks), (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens)

    result_a, result_b = await asyncio.gather(run("hello user-a"), run("hello user-b"))
    assert result_a == ("A1A2", (101, 11, 112))
    assert result_b == ("B1B2B3", (202, 22, 224))
