import os

from parsifal.utils.version import get_version

VERSION = (2, 2, 1, "final", 0)

# A release image carries its tag as the version (PARSIFAL_VERSION, a build argument of the Dockerfile set by the
# Release workflow); elsewhere it is the tuple above.
__version__ = os.environ.get("PARSIFAL_VERSION") or get_version(VERSION)
