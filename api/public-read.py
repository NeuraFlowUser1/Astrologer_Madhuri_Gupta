"""Project-contained public read; it never imports the booking application."""
import os
import sys
from pathlib import Path

UNAVAILABLE = b'{"code": "temporarily_unavailable", "message": "We cannot complete this request right now. Please try again shortly."}'


def unavailable(environ, start_response):
    start_response("503 Service Unavailable", [("Content-Type", "application/json"), ("Content-Length", str(len(UNAVAILABLE))),
        ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff")])
    return [UNAVAILABLE]


def _load():
    stage = "links"
    try:
        entry = Path(__file__).absolute()
        if any(path.is_symlink() for path in (entry, *entry.parents)):
            raise RuntimeError("Project entry point links are forbidden.")
        project = entry.parents[1]
        package = project / "appointment-system"
        sys.path[:0] = [str(package), str(package / "engine")]
        stage = "import"
        from appointment_system.public_read import create_public_read

        stage = "start"
        return create_public_read(project / "appointment-settings/project.json", dict(os.environ))
    except Exception as error:
        # One line in the host's log: the stage and the kind of failure, never its message or any value.
        print("appointment-system: the public read is unavailable (" + stage + "): " + type(error).__name__, file=sys.stderr)
        return unavailable


app = _load()
