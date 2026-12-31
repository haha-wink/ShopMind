from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class _CamelModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True, alias_generator=to_camel)


class HistoryTurn(_CamelModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=2000)


class AgentOptions(_CamelModel):
    reply_max_chars: int = Field(default=300, ge=1, le=1000)
    max_steps: int = Field(default=8, ge=1, le=20)
    degrade_on_tool_error: bool = True


class AgentRequest(_CamelModel):
    request_id: str = Field(min_length=1, max_length=64)
    conversation_id: str = Field(min_length=1, max_length=64)
    user_id: str = Field(min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=2000)
    history: list[HistoryTurn] = Field(default_factory=list, max_length=40)
    options: AgentOptions = Field(default_factory=AgentOptions)
