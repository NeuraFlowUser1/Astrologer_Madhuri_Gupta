"""The appointment change request models, read by the plug's actions; never initiates a refund."""
from uuid import UUID
from datetime import datetime
from pydantic import BaseModel,ConfigDict,Field,field_validator
from .studio_calendar import CalendarAction

class AppointmentDetail(BaseModel):
    model_config=ConfigDict(extra='forbid')
    claim_id:UUID

class BookingLookup(BaseModel):
    model_config=ConfigDict(extra='forbid')
    reference:UUID

class ActionResult(BaseModel):
    model_config=ConfigDict(extra='forbid')
    operation_id:UUID


class CancelAppointment(CalendarAction):
    claim_id:UUID
    expected_revision:int=Field(ge=1,lt=2147483647,strict=True)


class RescheduleAppointment(CancelAppointment):
    starts_at:datetime

    @field_validator('starts_at')
    @classmethod
    def zoned_minute(cls,value):
        if value.tzinfo is None or value.utcoffset() is None or value.second or value.microsecond:
            raise ValueError('Use a whole-minute time with a timezone.')
        return value
