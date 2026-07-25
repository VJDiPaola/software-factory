import pytest

from factory.spec import SpecError, load_spec


def _write(tmp_path, body: str):
    p = tmp_path / "spec.yaml"
    p.write_text(body, encoding="utf-8")
    return p


BASE = """
name: demo
goal: do a thing
units:
  - id: alpha
    goal: first
    owns: [a.py]
  - id: beta
    goal: second
    owns: [b.py]
    depends_on: [alpha]
"""


def test_loads_valid_spec(tmp_path):
    spec = load_spec(_write(tmp_path, BASE))
    assert spec.name == "demo"
    assert spec.unit_ids == {"alpha", "beta"}


def test_rejects_overlapping_ownership(tmp_path):
    """Disjoint ownership is the invariant parallel builders rest on."""
    body = """
name: demo
goal: g
units:
  - id: alpha
    goal: first
    owns: [shared.py]
  - id: beta
    goal: second
    owns: [shared.py]
"""
    with pytest.raises(SpecError, match="owned by both"):
        load_spec(_write(tmp_path, body))


def test_rejects_dependency_cycle(tmp_path):
    body = """
name: demo
goal: g
units:
  - id: alpha
    goal: first
    owns: [a.py]
    depends_on: [beta]
  - id: beta
    goal: second
    owns: [b.py]
    depends_on: [alpha]
"""
    with pytest.raises(SpecError, match="cycle"):
        load_spec(_write(tmp_path, body))


def test_rejects_self_dependency(tmp_path):
    body = """
name: demo
goal: g
units:
  - id: alpha
    goal: first
    owns: [a.py]
    depends_on: [alpha]
"""
    with pytest.raises(SpecError, match="depends on itself"):
        load_spec(_write(tmp_path, body))


def test_rejects_unknown_dependency(tmp_path):
    body = """
name: demo
goal: g
units:
  - id: alpha
    goal: first
    owns: [a.py]
    depends_on: [ghost]
"""
    with pytest.raises(SpecError, match="unknown unit"):
        load_spec(_write(tmp_path, body))


def test_rejects_duplicate_ids(tmp_path):
    body = """
name: demo
goal: g
units:
  - id: alpha
    goal: first
    owns: [a.py]
  - id: alpha
    goal: second
    owns: [b.py]
"""
    with pytest.raises(SpecError, match="duplicate unit ids"):
        load_spec(_write(tmp_path, body))


@pytest.mark.parametrize("path", [
    pytest.param("/etc/passwd", id="posix-absolute"),
    pytest.param("../escape.py", id="parent-traversal"),
    pytest.param("C:/Windows/system32/x.py", id="windows-drive"),
    pytest.param("a/../../b.py", id="nested-traversal"),
])
def test_rejects_unsafe_owned_paths(tmp_path, path):
    body = f"""
name: demo
goal: g
units:
  - id: alpha
    goal: first
    owns: ["{path}"]
"""
    with pytest.raises(SpecError, match="unsafe path"):
        load_spec(_write(tmp_path, body))


def test_rejects_unit_owning_nothing(tmp_path):
    body = """
name: demo
goal: g
units:
  - id: alpha
    goal: first
    owns: []
"""
    with pytest.raises(SpecError, match="owns no files"):
        load_spec(_write(tmp_path, body))


@pytest.mark.parametrize("path", [
    "/etc/passwd",
    r"\\server\share\x.py",
    r"\windows\absolute.py",
    r"C:\Windows\system32\x.py",
    "C:/Windows/system32/x.py",
    "../escape.py",
    "a/../../b.py",
    r"a\..\..\b.py",
    " leading-space.py",
    "",
])
def test_unsafe_path_detection_is_platform_independent(path):
    """`Path.is_absolute()` alone is not enough.

    On Windows it returns False for `/etc/passwd`, so a spec rejected on Linux
    would have been accepted on Windows. The boundary has to hold identically
    on every platform, so both path flavours are checked.
    """
    from factory.spec import _is_unsafe_path
    assert _is_unsafe_path(path) is True


@pytest.mark.parametrize("path", [
    "pkg/mod.py", "tests/test_x.py", "a/b/c/d.py", "file.py",
])
def test_ordinary_relative_paths_are_allowed(path):
    from factory.spec import _is_unsafe_path
    assert _is_unsafe_path(path) is False
