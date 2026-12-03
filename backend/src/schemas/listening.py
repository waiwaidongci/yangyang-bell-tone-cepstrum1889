"""Request and response shapes for the dual-striker listening board."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from src.enums import ListeningVerdict


class PairOrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    profile: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    bell: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    striker_a: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    striker_b: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    note: str = Field(default="", max_length=600)


class ListeningInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    verdict: ListeningVerdict
    note: str = Field(default="", max_length=600)


class WithdrawInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    reason: str = Field(default="", max_length=600)


class OrderItem(BaseModel):
    sequence: int
    kind: Literal["new_pair", "makeup"]
    status: Literal["accepted", "withdrawn"]
    profile: str
    bell: str
    note: str
    confirmed_at: datetime
    session_ids: list[str]


class SessionItem(BaseModel):
    session_id: str
    kind: Literal["new_pair", "makeup"]
    profile: str
    bell: str
    striker: str
    side: str
    status: Literal["scheduled", "heard", "withdrawn"]
    replaces_session: str | None


class VerdictItem(BaseModel):
    session_id: str
    bell: str
    profile: str
    striker: str
    verdict: ListeningVerdict
    note: str
    heard_by_name: str | None
    heard_at: datetime
