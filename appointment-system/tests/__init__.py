"""Master proof runs against the installed package, never a client import.

Chunk 03 (lane VR): every test process starts on the format 3 twin of `fixtures.business()` (versions 1 and 2 leave the
engine, plan §8); a test of version 1 or 2 behaviour binds its own profile."""
from appointment_system.configuration import configure
from .fixtures import installation
from .format_3_twin import business_3
configure(installation(),business_3())
