from pathlib import Path

import pytest

from jobradar.web.server import listen_host


def test_outside_a_container_it_listens_where_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JOBRADAR_CONTAINER", "1")  # set by hand, but no container around it
    assert listen_host("127.0.0.1", markers=(tmp_path / ".dockerenv",)) == "127.0.0.1"


def test_in_the_image_it_listens_on_the_containers_interfaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / ".dockerenv"
    marker.touch()
    monkeypatch.delenv("JOBRADAR_CONTAINER", raising=False)
    assert listen_host("127.0.0.1", markers=(marker,)) == "127.0.0.1"  # someone else's image
    monkeypatch.setenv("JOBRADAR_CONTAINER", "1")
    assert listen_host("127.0.0.1", markers=(marker,)) == "0.0.0.0"  # noqa: S104


def test_the_warm_up_builds_the_example_resume() -> None:
    import asyncio
    import shutil

    from jobradar.resume.warm import warm

    if not (shutil.which("tectonic") or shutil.which("pdflatex")):
        pytest.skip("no LaTeX engine here; the Docker build runs the warm-up")
    assert asyncio.run(warm()).stat().st_size > 1000
