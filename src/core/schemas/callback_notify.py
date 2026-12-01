from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class CallbackNotifyInDto(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    event_id: UUID
    occurred_at: AwareDatetime
    equestrian_id: UUID
    callback_request_id: UUID
    phone: str = Field(min_length=1, max_length=63)
    name: str | None = Field(default=None, max_length=127)
    comment: str | None = Field(default=None, max_length=2000)


class CallbackNotifyAcceptedDto(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: UUID
    status: Literal["accepted"] = "accepted"
