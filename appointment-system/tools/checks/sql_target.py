"""Owned, disconnected PostgreSQL proof targets. Never reads a customer DSN."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import fcntl
import atexit
import json
import os
import re
import shutil
import subprocess
import time
import tempfile

ROOT = Path(__file__).resolve().parents[2]
# One pin list for every user of the test images (chunk 04 E1): the backup restore check
# (`engine/appointment_system/backup/database.py`) reads the same file. Both are Debian images taken by digest.
PINS = ROOT/"contracts/postgres-images.json"
PINNED = re.compile(r"postgres@sha256:[0-9a-f]{64}")


def pinned_images(path=PINS):
    """The two digest-pinned images by major version; anything else in the file is refused."""
    images = json.loads(Path(path).read_text())["images"]
    if set(images) != {"16", "18"} or not all(type(image) is str and PINNED.fullmatch(image) for image in images.values()):
        raise ValueError("The PostgreSQL image pins must be exactly 16 and 18, each pinned by digest.")
    return {int(major): image for major, image in images.items()}


PG16, PG18 = map(pinned_images().get, (16, 18))
IMAGES = {
    "abs-implementation-pg16": PG16,
    "abs-implementation-pg18": PG18,
    # One target per lane of the plug's build, so lanes never queue on one lock.
    "abs-plug-p1-pg16": PG16,
    "abs-plug-p2-pg16": PG16,
    "abs-plug-p3-pg16": PG16,
    "abs-plug-p4-pg16": PG16,
    "abs-plug-t-pg16": PG16,
    "abs-plug-t-pg18": PG18,
    # PostgreSQL 18 twins of the lane targets, so lanes never queue on one PostgreSQL 18 lock.
    "abs-plug-p1-pg18": PG18,
    "abs-plug-p2-pg18": PG18,
    "abs-plug-p3-pg18": PG18,
    "abs-plug-p4-pg18": PG18,
    "abs-plug-p5-pg16": PG16,
    "abs-plug-p5-pg18": PG18,
    "abs-plug-p6-pg16": PG16,
    "abs-plug-p6-pg18": PG18,
}
LABEL = "abs-isolated-implementation"
# The container label key that marks a container as this tool's own.
LABEL_KEY = "booking-proof-purpose"
# Where `start` makes the native socket folders (`tempfile`'s own default, which `native_socket` requires).
SOCKETS = Path('/tmp')
_PROOF_LOCKS={}

def _release_proof_locks():
    for handle in _PROOF_LOCKS.values():handle.close()
    _PROOF_LOCKS.clear()

atexit.register(_release_proof_locks)


@contextmanager
def delegated_proof(name):
    """Let one awaited child process own the fixture, then restore our turn.

    Used only when the parent performs no SQL until the child exits. Without
    this handoff a full test run can hold the lock its own child needs.
    """
    if name not in IMAGES:
        raise ValueError('Only a declared isolated proof may be delegated.')
    previous=_PROOF_LOCKS.pop(name,None)
    if previous is not None:previous.close()
    try:yield
    finally:
        if previous is not None:SQLTarget(name)


# A hard core-file limit of one byte: a crashing PostgreSQL process in the container can then write no crash dump, which
# WSL's crash handler would otherwise place on the Windows drive. Only the hard 1-byte limit stops it (chunk 04's review);
# a soft limit of 0 does not.
CORE_LIMIT = ["--ulimit", "core=1:1"]


def core_limited(inspected):
    """True when `docker inspect`'s answer shows the container made with CORE_LIMIT (soft and hard core limit of one byte)."""
    try:
        limits = json.loads(inspected)[0]["HostConfig"]["Ulimits"] or []
        return any(item.get("Name") == "core" and item.get("Soft") == 1 and item.get("Hard") == 1 for item in limits)
    except (ValueError, LookupError, TypeError, AttributeError):
        return False


def command(arguments, *, body=None):
    return subprocess.run(["docker", *arguments], input=body, capture_output=True,
                          text=True, timeout=45)


class SQLTarget:
    def __init__(self, name):
        if name not in IMAGES:
            raise ValueError("Only the declared isolated targets may be used.")
        self.name = name
        if name not in _PROOF_LOCKS:
            handle=open('/tmp/'+name+'-proof.lock','a')
            fcntl.flock(handle.fileno(),fcntl.LOCK_EX)
            _PROOF_LOCKS[name]=handle

    def check_owned(self):
        result = command(["inspect", "--format", "{{index .Config.Labels \""+LABEL_KEY+"\"}}", self.name])
        if result.returncode or result.stdout.strip() != LABEL:
            raise ValueError("The target is not an owned test container.")
        detail = command(["inspect", "--format", "{{.HostConfig.NetworkMode}}|{{json .HostConfig.PortBindings}}", self.name])
        if detail.stdout.strip() not in ("none|null", "none|{}"):
            raise ValueError("The target must have no network or published ports.")

    def start(self, *, reset=False,native_socket=False):
        existing = command(["inspect", self.name])
        if not existing.returncode:
            self.check_owned()
            # A container made before the core-file limit is made again (its data lives in tmpfs, so a restart keeps none).
            reset = reset or not core_limited(existing.stdout)
            if reset:
                self._remove("Could not reset the owned test container.")
            else:
                # A power interruption can leave a valid owned container stopped.
                # Restart only after checking its purpose and disconnected network.
                started = command(["start", self.name])
                if started.returncode:
                    raise RuntimeError("Could not restart the owned test container.")
        if existing.returncode or reset:
            arguments=["run", "-d", "--name", self.name, "--network", "none", *CORE_LIMIT,
                               "--label", LABEL_KEY+"="+LABEL,
                               "--tmpfs", "/var/lib/postgresql", "--tmpfs", "/tmp",
                               "-e", "POSTGRES_HOST_AUTH_METHOD=trust"]
            if native_socket:
                # Synthetic native psycopg proof only. No TCP port, customer
                # password or network is exposed. The directory is newly owned.
                socket=Path(tempfile.mkdtemp(prefix='abs-native-socket-'))
                socket.chmod(0o777)
                (socket/'proof-target').write_text(LABEL+'\n'+self.name+'\n')
                arguments+=['--mount','type=bind,src='+str(socket)+',dst=/var/run/postgresql']
            created = command(arguments+[IMAGES[self.name]])
            if created.returncode:
                if native_socket:shutil.rmtree(socket)
                raise RuntimeError("Could not start the owned test container.")
        for _ in range(60):
            ready = command(["exec", "--user", "postgres", self.name, "pg_isready"])
            if not ready.returncode:
                self.check_owned()
                return
            time.sleep(.25)
        raise RuntimeError("The isolated database did not become ready.")

    def _socket_mounts(self):
        mounts=json.loads(command(['inspect','--format','{{json .Mounts}}',self.name]).stdout)
        return [Path(m['Source']) for m in mounts if m.get('Type')=='bind' and m.get('Destination')=='/var/run/postgresql']

    def _remove(self,failure):
        """Removes the container, its own anonymous data volume and the socket folder this module made for it, nothing else.

        The image gives that folder to its postgres user and makes it sticky, so from here it
        cannot be deleted. Only the container can hand it back, so it must still be running.
        """
        folder=self.native_socket() if self._socket_mounts() else None
        if folder is not None:
            if (command(["start",self.name]).returncode
                    or command(["exec","--user","root",self.name,"chown","-R",f"{os.getuid()}:{os.getgid()}","/var/run/postgresql"]).returncode):
                raise RuntimeError(failure)
        # -v: the image declares an anonymous data volume; without it every run leaves ~50-130 MB behind
        if command(["rm","-f","-v",self.name]).returncode:
            raise RuntimeError(failure)
        if folder is not None:shutil.rmtree(folder)

    def stop(self):
        """Leaves no container or socket folder behind, and releases (never deletes) the proof lock.

        The empty lock file stays: a run already waiting holds the old file once we let go, so a
        new file at the same path would let a third run lock it too and reset the target under it.
        """
        if not command(["inspect",self.name]).returncode:
            self.check_owned()
            self._remove("Could not remove the owned test container.")
        _PROOF_LOCKS.pop(self.name).close()

    def sweep_orphan_sockets(self):
        """Hands back and deletes this target's socket folders that no container mounts any more; returns them.

        A container removed without handing its folder back first (the 1.x tools' `--reset`, which the move and
        upgrade proofs run, or a run killed half-way) leaves a folder the image's postgres user owns, which this
        user cannot delete. Only folders this tool made for this very target are touched, only under its proof
        lock, and only when every container's mounts could be read; each is handed back by a throwaway,
        disconnected container of the target's own pinned image, then deleted. A folder that cannot be handed
        back is left as it is.
        """
        if self.name not in _PROOF_LOCKS:raise ValueError('The proof lock is not held.')
        listed=command(['ps','-aq','--no-trunc'])
        if listed.returncode:return []
        mounted=set()
        if listed.stdout.split():
            detail=command(['inspect','--format','{{json .Mounts}}',*listed.stdout.split()])
            if detail.returncode:return []
            for line in detail.stdout.splitlines():
                mounted.update(str(m.get('Source')) for m in json.loads(line) or [])
        removed=[]
        for path in sorted(SOCKETS.glob('abs-native-socket-*')):
            try:
                if (path.is_symlink() or not path.is_dir() or str(path) in mounted
                        or (path/'proof-target').read_text()!=LABEL+'\n'+self.name+'\n'):continue
            except OSError:continue
            # The throwaway container carries the same hard 1-byte core-file limit as the targets (chunk 07 C12).
            handed=command(['run','--rm','--network','none',*CORE_LIMIT,'--label',LABEL_KEY+'='+LABEL,'--user','root',
                            '--mount','type=bind,src='+str(path)+',dst=/handback','--entrypoint','chown',
                            IMAGES[self.name],'-R',f'{os.getuid()}:{os.getgid()}','/handback'])
            if handed.returncode:continue
            shutil.rmtree(path);removed.append(str(path))
        return removed

    def native_socket(self):
        self.check_owned()
        candidates=self._socket_mounts()
        if len(candidates)!=1:raise ValueError('Declared native proof socket is missing.')
        path=candidates[0]
        if (path.is_symlink() or path.parent!=Path('/tmp') or not path.name.startswith('abs-native-socket-')
            or (path/'proof-target').read_text()!=LABEL+'\n'+self.name+'\n'):
            raise ValueError('Native proof socket is not owned.')
        return str(path)

    def sql(self, statement, *, role="postgres", check=True):
        if role not in ("postgres", "appointment_system_web", "abs_staff", "abs_worker",
                        "abs_company", "abs_provider", "abs_backup", "abs_maintenance",
                        "abs_journal", "appointment_system_public_read"):
            raise ValueError("Unknown isolated role.")
        result = command(["exec", "-i", "--user", "postgres", self.name,
                          "psql", "-X", "-U", role, "-d", "postgres",
                          "-v", "ON_ERROR_STOP=1", "-Atq"], body=statement)
        if result.returncode and check:
            raise AssertionError("Isolated SQL failed: " + result.stderr[:1400])
        return result

    def scalar(self, statement, *, role="postgres"):
        return self.sql(statement, role=role).stdout.strip()

    def value(self, statement, *, role="postgres"):
        value=self.scalar(statement, role=role)
        return None if value=='' else json.loads(value)

    def migrate(self):
        self.check_owned()
        paths = sorted((ROOT/"engine/appointment_system/migrations").glob("[0-9][0-9][0-9]_*.sql"))
        existing={}
        if self.scalar("SELECT to_regclass('appointment_system.schema_migrations') IS NOT NULL;")=='t':
            existing=self.value("SELECT coalesce(jsonb_object_agg(version,sha256),'{}'::jsonb) FROM appointment_system.schema_migrations;")
        known={path.name for path in paths}
        if set(existing)-known:raise AssertionError('The isolated target has unknown migrations; rebuild it explicitly.')
        for path in paths:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if path.name in existing:
                if existing[path.name]!=digest:
                    raise AssertionError('Applied migration changed: '+path.name+'; rebuild the isolated target explicitly.')
                continue
            self.sql("BEGIN;\n"+path.read_text()+"\nINSERT INTO appointment_system.schema_migrations"
                     "(version,sha256) VALUES ('"+path.name+"','"+digest+"');\nCOMMIT;")
        return len(paths)


def literal(value):
    if value is None:return 'NULL'
    if type(value) is bool:return 'true' if value else 'false'
    if type(value) is int and -9223372036854775808<=value<=9223372036854775807:return str(value)
    if type(value) in (dict, list):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if type(value) is not str:
        raise ValueError("Test literals must be text, JSON, a bounded integer, boolean or null.")
    return "'" + value.replace("'", "''") + "'"


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=IMAGES)
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--native-socket",action="store_true")
    parser.add_argument("--stop",action="store_true")
    arguments = parser.parse_args(argv)
    target = SQLTarget(arguments.target)
    if arguments.stop:
        # Under the proof lock, before `stop` lets it go: the live container's own folder is still mounted, so it stays
        # for `stop` to hand back; only earlier containers' leftovers go.
        target.sweep_orphan_sockets()
        target.stop()
        print(json.dumps({"target":target.name,"status":"removed"}))
    else:
        target.start(reset=arguments.reset,native_socket=arguments.native_socket)
        target.sweep_orphan_sockets()
        count = target.migrate()
        print(json.dumps({"target":target.name,"migrations":count,"network":"none","status":"ready"}))


if __name__ == "__main__":
    main()
