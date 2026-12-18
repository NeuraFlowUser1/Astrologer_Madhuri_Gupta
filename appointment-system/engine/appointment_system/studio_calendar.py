"""The calendar's request models, read by the plug's actions (the studio's calendar routes are gone)."""
from datetime import date, datetime, timedelta
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EmptyRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')

class LocalTime(BaseModel):
    model_config=ConfigDict(extra='forbid')
    local:str=Field(pattern=r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$',max_length=16)
    timezone:str=Field(min_length=1,max_length=100)

class CalendarDay(BaseModel):
    model_config = ConfigDict(extra='forbid')
    day: date
    after: UUID | None = None

class PendingAction(BaseModel):
    model_config=ConfigDict(extra='forbid')
    operation_id:UUID

class CalendarMonth(BaseModel):
    model_config=ConfigDict(extra='forbid')
    month:date


class CalendarAction(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    operation_id: UUID
    reason: str = Field(min_length=2, max_length=500)

    @field_validator('reason')
    @classmethod
    def clean_reason(cls, value):
        if any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise ValueError('Use a single-line reason.')
        return value


class CloseTime(CalendarAction):
    starts_at: datetime
    ends_at: datetime
    resource_id: str | None = Field(default=None,pattern=r'^(?:\*|[a-z0-9][a-z0-9-]{0,79})$')

    @model_validator(mode='after')
    def valid_interval(self):
        if any(t.tzinfo is None or t.utcoffset() is None or t.second or t.microsecond
               for t in (self.starts_at, self.ends_at)):
            raise ValueError('Use whole-minute times with a timezone.')
        if not timedelta(0) < self.ends_at-self.starts_at <= timedelta(days=31):
            raise ValueError('Choose a period of at most31 days.')
        return self


class ReopenTime(CalendarAction):
    claim_id: UUID
