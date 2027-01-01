"""understudy - record tool calls once, replay them deterministically.

from understudy import Recorder

rec = Recorder("cassettes/weather.json", mode="record")
get_weather = rec.tool(get_weather)
get_weather("Pune")
rec.close()

rec = Recorder("cassettes/weather.json", mode="replay")
get_weather = rec.tool(get_weather)
get_weather("Pune")   # answered from the cassette, no network
"""

from .cassette import (
    GENESIS,
    REDACTED,
    SCHEMA,
    Cassette,
    CassetteFormatError,
    Entry,
    Redactor,
    Verification,
    canonical,
    digest,
)
from .diff import Change, DiffReport, compare
from .recorder import (
    CassetteExhausted,
    CassetteIntegrityError,
    CassetteMismatch,
    PassthroughRecorder,
    RecordedError,
    Recorder,
    UnderstudyError,
    session_from_env,
)

try:  # the installed distribution is the single source of truth
    from importlib.metadata import version as _distribution_version

    __version__ = _distribution_version("understudy-cli")
except Exception:  # running from a source tree that was never installed
    __version__ = "1.0.2"

__all__ = [
    "GENESIS",
    "REDACTED",
    "SCHEMA",
    "Cassette",
    "CassetteExhausted",
    "CassetteFormatError",
    "CassetteIntegrityError",
    "CassetteMismatch",
    "Change",
    "DiffReport",
    "Entry",
    "PassthroughRecorder",
    "RecordedError",
    "Recorder",
    "Redactor",
    "UnderstudyError",
    "Verification",
    "canonical",
    "compare",
    "digest",
    "session_from_env",
    "__version__",
]
