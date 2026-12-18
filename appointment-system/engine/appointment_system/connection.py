"""Match every protected connection against independently declared project facts."""
import os
import psycopg
from psycopg.conninfo import conninfo_to_dict
from .configuration import installation
from .errors import Rejected


class StorageUnavailable(Exception):
    pass


def judged_config(dsn,target,*,purpose="web"):
    """One login judged against one declared target: the bound installation's (`checked_config`), or the declared
    installation a team tool reads from its project file without binding it (`tools/install/move.py`, rc.2: the move
    binds no installation to its process, because the website's business document is still 1.x's until its step 4)."""
    try:
        config=conninfo_to_dict(dsn) if dsn else {}
        allowed={"host","port","dbname","user","password","sslmode","sslrootcert","channel_binding"}
        if (config.get("host")!=target["host"]
            or config.get("dbname")!=target["database"] or config.get("user")!=target["role"]
            or config.get("port","5432")!=str(target["port"]) or set(config)-allowed
            or not config.get("password") or config.get("sslmode") not in ("require","verify-full")
            or config.get("channel_binding","prefer") not in ("prefer","require")
            or any(os.environ.get(name) for name in ("PGOPTIONS","PGSERVICE","PGSERVICEFILE","PGHOST","PGHOSTADDR"))
            or "-pooler" in target["host"] and target["pooling"] is not True
            or purpose in ("backup","migration","maintenance") and target["pooling"] is not False):
            raise ValueError()
        return config
    except (psycopg.Error,ValueError,KeyError,TypeError,Rejected):
        raise StorageUnavailable("This operation requires its declared protected database connection.") from None


def checked_config(dsn,expected_host,*,purpose="web"):
    try:
        target=installation()["database_targets"][purpose]
        if expected_host!=target["host"]:raise ValueError()
    except (psycopg.Error,ValueError,KeyError,TypeError,Rejected):
        raise StorageUnavailable("This operation requires its declared protected database connection.") from None
    return judged_config(dsn,target,purpose=purpose)
