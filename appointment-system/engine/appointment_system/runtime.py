"""Verify this whole contained copy once, then bind its own immutable identity.

`contained_release()` is the strict check every tool and entry uses: it refuses a development build. The hosted
entries bind through `hosted_release()` and the set-up tools through `operator_release()`, both the same strict check.
D-116's value (`BOOKING_DEVELOPMENT_HOSTING`) once let those two accept a development build for one named
installation; that relaxation was removed in 2.0.0-rc.2 (RD-72), and both refuse the value wherever it is present
(`tools/install/package.refuse_development_hosting`), before the copy is verified.
"""
from pathlib import Path
from functools import lru_cache


def _package_root():
    path=Path(__file__).absolute()
    if any(value.is_symlink() for value in (path,*path.parents)):
        raise ValueError('Contained package links are forbidden.')
    return path.parents[2]


def _bound_project(root,project_file):
    path=Path(project_file).absolute()
    if (path!=root.parent/'appointment-settings/project.json'
        or any(value.is_symlink() for value in (path,*path.parents))):
        raise ValueError('This package requires its own project settings.')
    return path


@lru_cache(maxsize=1)
def contained_release():
    root=_package_root()
    from tools.install.package import verify
    return root,verify(root)['content_digest']


@lru_cache(maxsize=4)
def _hosted(project_file):
    root=_package_root()
    _bound_project(root,project_file)
    from tools.install.package import verify
    return root,verify(root)['content_digest']


def hosted_release(project_file,environment):
    """The hosted entries' binding, once per process at load: (root, digest), the strict check of this copy for its own
    project file. With D-116's value present it refuses before anything is verified or cached (the entry then answers
    503)."""
    from tools.install.package import refuse_development_hosting
    refuse_development_hosting(environment)
    return _hosted(str(Path(project_file).absolute()))


def operator_release(environment):
    """The set-up tools' binding: (root, digest), the strict check; refused when D-116's value is present."""
    from tools.install.package import refuse_development_hosting
    refuse_development_hosting(environment)
    return contained_release()


def create_application(project_file,environment):
    root,digest=hosted_release(project_file,environment)
    path=_bound_project(root,project_file)
    from .configuration import load
    load(path)
    # The page-clearing call (S16) of this process: after each committed change of the public read.
    from . import site_purge
    site_purge.configure(environment)
    # Provider modules are imported only after the process identity is bound.
    from .hosting import create_hosted_application
    application=create_hosted_application(environment,release_digest=digest)
    return site_purge.after_response(application)
