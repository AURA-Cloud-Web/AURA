"""The packages that Render installs are the ones requirements-lite.txt asks for."""
from pathlib import Path

import pytest

packaging = pytest.importorskip("packaging.requirements")
from packaging.utils import canonicalize_name  # noqa: E402

SERVER = Path(__file__).resolve().parents[1]


def read(name):
    """Every requirement of a file, with its hashes."""
    text = (SERVER / name).read_text(encoding="utf-8").replace("\\\n", " ")
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#")]
    parsed = [(packaging.Requirement(line.split(" --hash=")[0]), line.count("--hash=sha256:")) for line in lines]
    return {canonicalize_name(wanted.name): (wanted, hashes) for wanted, hashes in parsed}


def test_the_lock_answers_every_requirement():
    locked = read("requirements-lite.lock.txt")
    wrong = []
    for name, (wanted, _) in read("requirements-lite.txt").items():
        if name not in locked:
            wrong.append(f"{name} is missing")
            continue
        (pin,) = locked[name][0].specifier
        if not wanted.specifier.contains(pin.version, prereleases=True):
            wrong.append(f"{name} {pin.version} is not {wanted.specifier}")
    assert not wrong, "Write requirements-lite.lock.txt again, its first lines say how: " + ", ".join(wrong)


def test_every_package_has_one_version_and_a_hash():
    for name, (pin, hashes) in read("requirements-lite.lock.txt").items():
        assert [spec.operator for spec in pin.specifier] == ["=="], name
        assert hashes, name
