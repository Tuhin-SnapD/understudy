from importlib.metadata import version

import understudy


def test_version_matches_installed_distribution():
    assert understudy.__version__ == version("understudy-cli")
