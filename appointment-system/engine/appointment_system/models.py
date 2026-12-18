"""Strict booking inputs, deliberately independent of enquiry verification."""

from datetime import date, datetime, timezone
from uuid import UUID
from typing import Literal

import phonenumbers
from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_serializer, model_validator


# Chunk 04's request members (A1 and B4): left out of a request's dump while unset (`BookingRequest`).
CHUNK_04_MEMBERS = ('payment', 'booker_name', 'relation', 'age_years', 'guardian')


class BookingInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    request_id: UUID
    full_name: str = Field(min_length=2, max_length=100)
    email: EmailStr = Field(max_length=254)
    phone: str = Field(default='', max_length=32)
    service_id: str = Field(pattern=r'^[a-z0-9][a-z0-9-]{0,79}$')
    quote_version: str = Field(pattern=r'^[a-f0-9]{64}$')
    starts_at: datetime
    questions: int = Field(default=1,ge=1,le=10,strict=True)
    verification_grant: str | None = Field(default=None,max_length=256)
    birth_date: date | None = None
    birth_time: str = Field(default='', pattern=r'^(?:|(?:[01][0-9]|2[0-3]):[0-5][0-9])$')
    birth_place: str = Field(default='', max_length=200)
    notes: str = Field(default='', max_length=4000)

    @field_validator('full_name', 'birth_place', 'notes')
    @classmethod
    def no_controls(cls, value):
        if any((ord(c) < 32 and c not in '\n\t') or ord(c) == 127 for c in value):
            raise ValueError('Please remove unsupported control characters.')
        return value

    @field_validator('email')
    @classmethod
    def normalize_email(cls, value):
        return value.lower()

    @field_validator('phone')
    @classmethod
    def international_mobile(cls, value):
        if value == '':
            return value
        if not value.startswith('+'):
            raise ValueError('Include your country code, for example +91.')
        try:
            number = phonenumbers.parse(value, None)
        except phonenumbers.NumberParseException:
            raise ValueError('Please enter a valid mobile number.') from None
        if (number.extension or not phonenumbers.is_valid_number(number) or
                phonenumbers.number_type(number) not in (
                    phonenumbers.PhoneNumberType.MOBILE,
                    phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE)):
            raise ValueError('Please enter a valid mobile number without an extension.')
        return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164)

    @field_validator('starts_at')
    @classmethod
    def aware_time(cls, value):
        if value.tzinfo is None or value.utcoffset() is None or value.second or value.microsecond:
            raise ValueError('Please choose a valid appointment time.')
        return value.astimezone(timezone.utc)


class Person2(BaseModel):
    """The second person of a pair service (session 3.4, plan §4.16): checked like the first person.

    The birth fields only while the site asks for birth details; the database judges which ones the
    service requires (052's checkout_details_reason)."""
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=2, max_length=100)
    birth_date: date | None = None
    birth_time: str = Field(default='', pattern=r'^(?:|(?:[01][0-9]|2[0-3]):[0-5][0-9])$')
    birth_place: str = Field(default='', max_length=200)

    @field_validator('name', 'birth_place')
    @classmethod
    def no_controls(cls, value):
        return BookingInput.no_controls(value)


class BookingRequest(BookingInput):
    """V3 permits no email; V1/V2 keep their mandatory-email retry contracts.

    Chunk 03 (plan section 8.1): the version 1/2 shapes are kept for one purpose, a request made on a 1.x website's
    page before its move and retried after it: the database answers its committed admission with `existing` (the
    receipt) before any shape check, against the request's original fingerprint (`storage.reserve`), and anything
    else with `upgrade_required`; checkout reserves them against no merchant.

    A settings-format-3 request carries the promise hash instead of the
    whole-document quote, plus who the consultation is for (S18, chunk 02).
    From session 3.4 it also names the page's language and, for a pair service,
    the second person; a direct booking carries the phone code's grant (or,
    with the owner's code switch off, a Turnstile token). The token is checked
    by Python and never forwarded; `turnstile` itself is never a field, so a
    request that sends it is refused (plan §4.15 point 3).
    """
    normalization_version: Literal[1, 2, 3] = 2
    email: EmailStr | None = Field(default=None, max_length=254)
    payment_method: Literal['online', 'at_clinic'] | None = None
    quote_version: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    promise: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    booking_for: Literal['self', 'other'] | None = None
    declaration: Literal[True] | None = None
    # Chunk 04 (B1, RD-95, request W-1): Hinglish is `hi-Latn`.
    language: Literal['en', 'hi', 'hi-Latn'] | None = None
    person2: Person2 | None = None
    phone_grant: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    turnstile_token: str | None = Field(default=None, min_length=1, max_length=2048)
    # Chunk 02 (G1): the visitor's chosen meeting kind, for a service offering several; the database judges it.
    meeting: Literal['google_meet', 'phone', 'in_person'] | None = None
    # Chunk 04 (A1, RD-88): the visitor's route, sent when the provider offers both; the database judges whether it is
    # offered now (`option_unavailable`) and asks for it when two are offered and none is sent (`payment_choice_required`).
    payment: Literal['online', 'direct'] | None = None
    # Chunk 04 (B4, RD-79): who books for someone else and how they are related; the patient's age while the website
    # asks it; a parent's or guardian's agreement (only the value true). The database judges the website's `ages`
    # rule (`option_unavailable`, `guardian_required`); this model judges each value and that the booker's members
    # come only with `booking_for: other`.
    booker_name: str | None = Field(default=None, min_length=2, max_length=100)
    relation: Literal['parent', 'child', 'spouse', 'sibling', 'other_family', 'friend', 'ward'] | None = None
    age_years: int | None = Field(default=None, ge=0, le=120, strict=True)
    guardian: Literal[True] | None = None

    @model_serializer(mode='wrap')
    def without_unset_chunk_04_members(self, handler):
        # A request that does not use chunk 04's members dumps exactly as before 078, so its fingerprint (computed by
        # `storage.reserve` over this dump) is byte-identical: the rule the store keeps for every optional member.
        data = handler(self)
        for name in CHUNK_04_MEMBERS:
            if data.get(name) is None:
                data.pop(name, None)
        return data

    @field_validator('booker_name')
    @classmethod
    def booker_without_controls(cls, value):
        if value is not None and any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value):
            raise ValueError('Please remove unsupported control characters.')
        return value

    @field_validator('guardian', mode='before')
    @classmethod
    def explicit_guardian(cls, value):
        # The guardian's agreement is the JSON value true, never a number or text.
        if value is not None and value is not True:
            raise ValueError("Please confirm the parent's or guardian's agreement.")
        return value

    @field_validator('normalization_version', mode='before')
    @classmethod
    def explicit_normalization_version(cls, value):
        if type(value) is not int or value not in (1, 2, 3):
            raise ValueError('Use an explicit supported request version.')
        return value

    @field_validator('declaration', mode='before')
    @classmethod
    def explicit_declaration(cls, value):
        # The permission tick is the JSON value true, never a number or text.
        if value is not None and value is not True:
            raise ValueError('Please confirm the permission statement.')
        return value

    @field_validator('email')
    @classmethod
    def normalize_email(cls, value):
        # EmailStr already normalizes the domain; the local part can be case
        # sensitive and is not silently rewritten for new requests.
        return value

    @field_validator('email', mode='before')
    @classmethod
    def absent_email(cls, value):
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode='after')
    def legacy_normalization(self):
        if self.email is None:
            if self.normalization_version != 3:
                raise ValueError('Email is required for this request version.')
            if self.verification_grant is not None:
                raise ValueError('Email verification requires an email address.')
        if self.normalization_version == 1:
            self.email = self.email.lower()
        return self

    @model_validator(mode='after')
    def one_terms_contract(self):
        if (self.quote_version is None) == (self.promise is None):
            raise ValueError('Use exactly one of the quote and the promise.')
        if self.promise is not None:
            if self.normalization_version != 3 or self.payment_method is not None:
                raise ValueError('Please refresh the booking page to use the current booking options.')
            if self.booking_for is None or (self.declaration is True) != (self.booking_for == 'other'):
                raise ValueError('Please say who the consultation is for.')
            if self.language is None:
                raise ValueError('Please refresh the booking page to use the current booking options.')
            # Chunk 04 (B4): the booker's name, the relation and the guardian's agreement only for someone else.
            if self.booking_for != 'other' and (self.booker_name is not None or self.relation is not None
                                                or self.guardian is not None):
                raise ValueError('Please say who the consultation is for.')
        elif (self.booking_for is not None or self.declaration is not None or self.language is not None
              or self.person2 is not None or self.phone_grant is not None or self.turnstile_token is not None
              or self.meeting is not None or self.payment is not None or self.booker_name is not None
              or self.relation is not None or self.age_years is not None or self.guardian is not None):
            raise ValueError('Please refresh the booking page to use the current booking options.')
        return self
