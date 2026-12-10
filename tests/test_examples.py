import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

from jobradar.examples import example_file

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["config.example.yaml", "profile.example.yaml", "env.example"])
def test_init_finds_every_example_from_a_source_checkout(name: str) -> None:
    assert example_file(name).is_file()


def test_the_wheel_carries_the_examples(tmp_path: Path) -> None:
    """`jobradar init` after a pip install reads these, so a wheel without them can't set up."""
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("needs uv to build the wheel")
    subprocess.run([uv, "build", "-q", "--wheel", "-o", str(tmp_path), str(ROOT)], check=True)  # noqa: S603
    wheel = next(tmp_path.glob("*.whl"))
    names = set(zipfile.ZipFile(wheel).namelist())
    for name in ["config.example.yaml", "profile.example.yaml", "env.example"]:
        packaged = f"jobradar/examples/{name}"
        assert packaged in names
        root_name = ".env.example" if name == "env.example" else name
        assert zipfile.ZipFile(wheel).read(packaged) == (ROOT / root_name).read_bytes()
