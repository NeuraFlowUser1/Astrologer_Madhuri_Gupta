"""The contact correction's request model; no customer code or replacement secret."""
from typing import Literal
from uuid import UUID
from pydantic import EmailStr,Field,field_validator,model_validator
from .models import BookingInput
from .studio_calendar import CalendarAction


class SupportChange(CalendarAction):
    reference:UUID
    expected_revision:int=Field(ge=1,lt=2147483647,strict=True)
    action:Literal['contact_correction']
    # Required for every booking paid online (and every version 1/2 booking) as before; only a format 3
    # booking paid to her at the consultation (`direct`) has no payment to name (session 3.4, C31).
    verified_payment_id:str|None=Field(default=None,pattern=r'^pay_[A-Za-z0-9]{1,64}$')
    verification_confirmed:Literal[True]
    email:EmailStr|None=Field(default=None,max_length=254)
    phone:str|None=Field(default=None,min_length=7,max_length=32)

    @field_validator('verification_confirmed',mode='before')
    @classmethod
    def explicit_acknowledgement(cls,value):
        if value is not True:raise ValueError('Complete the approved callback verification first.')
        return value

    @field_validator('phone')
    @classmethod
    def mobile(cls,value):
        return BookingInput.international_mobile(value) if value is not None else None

    @model_validator(mode='after')
    def action_fields(self):
        if self.action=='contact_correction' and self.phone is None:raise ValueError('Mobile is required.')
        return self
