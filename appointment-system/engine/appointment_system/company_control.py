"""What the company routes leave behind in 2.0 (contract `docs/room-plug.md` §22).

The owner's sign-in, "Your account", the provider sign-in administration and the company pages are gone: the room
replaces them and reaches the website only through the plug. Kept here: the private headers the approval page and the
plug answer with, the CSRF shape check, the approval page's asset folder, and the worker's publication route.
"""
import base64
import hashlib
import re
from pathlib import Path
from fastapi import APIRouter,Request
from pydantic import BaseModel,ConfigDict
from .configuration import project_id
from .service_control import ControlError

ASSETS=Path(__file__).parent/"company_assets"


def approval_style():
    """The approval page carries its own inline style (contract §22): the policy allows exactly that block, by hash."""
    source=(ASSETS/"google-repair.html").read_text()
    block=source.split("<style>",1)[1].split("</style>",1)[0]
    return "'sha256-"+base64.b64encode(hashlib.sha256(block.encode()).digest()).decode()+"'"


PRIVATE_HEADERS={"Cache-Control":"private, no-store","Pragma":"no-cache",
 "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff",
 "X-Robots-Tag":"noindex, nofollow","Content-Security-Policy":
 "default-src 'none'; script-src 'self'; style-src "+approval_style()+"; connect-src 'self'; "
 "img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"}


class EmptyRequest(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True)


def re_full_csrf(value):
    return type(value) is str and re.fullmatch(r"[a-f0-9]{64}",value) is not None


def router(*,publisher=None,worker_key=None):
    """The worker's publication route: it publishes the booking state the company switch saved (the plug's
    `site.booking` and the operator's `booking-off`/`booking-on` ring the worker, which calls it)."""
    routes=APIRouter()

    @routes.post("/api/internal/service-control/publish")
    def publish(body:EmptyRequest,request:Request):
        valid=worker_key.accepts(request.headers) if hasattr(worker_key,"accepts") else False
        if valid is not True:raise ControlError("company_worker_unauthorized",401)
        if publisher is None:raise ControlError("publication_configuration")
        return dict(application=project_id(),**publisher())

    return routes
