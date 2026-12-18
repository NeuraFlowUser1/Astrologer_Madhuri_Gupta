"""Project-contained appointment application; no account work runs on import."""
import os
import sys
from pathlib import Path

UNAVAILABLE = b'{"code": "temporarily_unavailable", "message": "We cannot complete this request right now. Please try again shortly."}'
HEADERS = [(b"content-type", b"application/json"), (b"content-length", str(len(UNAVAILABLE)).encode()),
    (b"cache-control", b"no-store"), (b"referrer-policy", b"no-referrer"), (b"x-content-type-options", b"nosniff")]


async def unavailable(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] == "http":
        await send({"type": "http.response.start", "status": 503, "headers": HEADERS})
        await send({"type": "http.response.body", "body": UNAVAILABLE})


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
        from appointment_system.runtime import create_application

        stage = "start"
        return create_application(project / "appointment-settings/project.json", dict(os.environ))
    except Exception as error:
        # One line in the host's log: the stage and the kind of failure, never its message or any value.
        print("appointment-system: the booking application is unavailable (" + stage + "): " + type(error).__name__, file=sys.stderr)
        return unavailable


app = _load()
