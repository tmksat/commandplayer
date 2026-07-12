"""Setuptools compatibility entry point for CommandPlayer."""

from pathlib import Path
import re

from setuptools import find_packages, setup


ROOT_DIR = Path(__file__).parent
INIT_FILE = ROOT_DIR / "commandplayer" / "__init__.py"


def read_version() -> str:
    """Read the package version without importing application modules."""
    version_match = re.search(
        r'^__version__ = ["\']([^"\']+)["\']',
        INIT_FILE.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    if version_match is None:
        raise RuntimeError("Unable to find __version__ in commandplayer.")
    return version_match.group(1)


setup(
    name="commandplayer",
    version=read_version(),
    description="A customizable GUI-based command execution tool.",
    long_description=(ROOT_DIR / "README.md").read_text(encoding="utf-8"),
    long_description_content_type="text/markdown",
    author="Tomoki Sato",
    license="MIT",
    python_requires=">=3.8",
    packages=find_packages(include=["commandplayer*"]),
    entry_points={
        "console_scripts": [
            "commandplayer=commandplayer.__main__:main",
        ],
    },
)
