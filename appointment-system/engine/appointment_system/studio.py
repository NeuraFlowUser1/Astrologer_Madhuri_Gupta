"""The Google services every Google path needs: the approval page, the plug's Google actions and the worker.

The studio's pages, its Google sign-in, its data routes and its staff-session ring are gone (2.0, chunk 01: the room
replaces them and reaches the website only through the plug), so the staff-session ring's hosting value is not read.
"""

import binascii
from dataclasses import dataclass, field

from .errors import Rejected
from .google_oauth import GoogleFailure, GoogleOAuth, OAuthSettings, GrantCipher


@dataclass(frozen=True)
class StudioServices:
    google: object = field(repr=False)
    cipher: object = field(repr=False)
    resources: object = field(default=None,repr=False)

    @classmethod
    def from_environment(cls, environment):
        try:
            config = OAuthSettings.from_environment(environment)
            from .secret_configuration import ring
            from .keys import independent
            grant=ring(environment,'BOOKING_GOOGLE_TOKEN_KEYS','google-grant')
            from .google_resources import Resources
            try:
                resources=Resources.from_environment(environment)
                independent((grant,resources.cipher.ring))
            except (KeyError,ValueError,TypeError,GoogleFailure,Rejected):
                resources=None
            return cls(GoogleOAuth(config), GrantCipher(config.client_id, grant,
                environment.get('BOOKING_LEGACY_GOOGLE_GRANTS')), resources)
        except (KeyError, ValueError, TypeError, binascii.Error, GoogleFailure):
            raise ValueError('Private access configuration is missing.') from None
