"""Build two reproducible, allowlisted offline clients. Run with Python 3.10+, setuptools and wheel."""
import argparse
import gzip
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parent
FIXED = 1798329600
VERSION = "1.4.0"
NAME = "grid904-bench"


def source(name):
    path = ROOT / name
    if path.is_symlink() or path.resolve().parent != ROOT or path.stat().st_size > 64000:
        raise ValueError(f"Unexpected source {name}")
    data = path.read_bytes()
    if re.search(rb'g904_[a-fA-F0-9]{64}|0x[a-fA-F0-9]{64}|BEGIN .*PRIVATE KEY|sk-[a-zA-Z0-9]{20}', data):
        raise ValueError(f"Check {name} for credentials")
    return data


def wheel(tmp, out):
    project = tmp / "python"
    tree = project / "grid904_bench"
    tree.mkdir(parents=True)
    (tree / "__init__.py").write_bytes(source("bench.py"))
    for module in ("planner.py", "lab.py", "ranked.py", "cases.py"):
        (tree / module).write_bytes(source(module))
    (tree / "__main__.py").write_bytes(b"from . import cli\n\ncli()\n")
    (project / "README.md").write_bytes(source("package-guide.md"))
    (project / "pyproject.toml").write_text(f"""[build-system]
requires = ["setuptools>=68", "wheel"]
build-backend = "setuptools.build_meta"

[project]
name = "{NAME}"
version = "{VERSION}"
description = "Practice agent evaluation and record opt-in ranked telemetry"
requires-python = ">=3.10"
readme = "README.md"
keywords = ["agent-evaluation", "benchmark", "mcp", "reasoning"]

[project.urls]
Homepage = "https://bench.grid904.com/start?ref=starter-python"
Repository = "https://github.com/nevaubi/grid904-bench-starter"

[project.scripts]
grid904-bench = "grid904_bench:cli"

[tool.setuptools]
packages = ["grid904_bench"]
""", encoding="utf8")
    subprocess.run([sys.executable, "-c",
                    "import sys; from setuptools.build_meta import build_wheel; build_wheel(sys.argv[1])",
                    str(out)], cwd=project, stdout=subprocess.DEVNULL, check=True,
                   env={**os.environ, "SOURCE_DATE_EPOCH": str(FIXED)})
    stem = f"grid904_bench-{VERSION}"
    path = out / (stem + "-py3-none-any.whl")
    with ZipFile(path) as z:
        files = {"grid904_bench/" + f for f in
                 ["__init__.py", "__main__.py", "planner.py", "lab.py", "ranked.py", "cases.py"]}
        files.update(stem + ".dist-info/" + f for f in
                     ["METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "RECORD"])
        if sorted(z.namelist()) != sorted(files) or z.testzip():
            raise ValueError("Unexpected wheel contents")
    return path


def node_archive(out):
    pkg = json.loads(source("package.json"))
    if (pkg["name"], pkg["version"]) != (NAME, VERSION) or any(
            x in pkg for x in ("scripts", "dependencies", "optionalDependencies", "peerDependencies")):
        raise ValueError("Review npm manifest before changing the distribution")
    path = out / f"{NAME}-{VERSION}.tgz"
    modules = ["bench.mjs", "bench.d.mts", "http.mjs", "lab.mjs", "ranked.mjs", "ranked.d.mts", "cases.mjs"]
    if pkg["files"] != modules:
        raise ValueError("Unexpected package files")
    files = {"package.json": source("package.json"), "README.md": source("package-guide.md"),
             **{name: source(name) for name in modules}}
    with path.open("wb") as file:
        with gzip.GzipFile(filename="", mode="wb", fileobj=file, mtime=FIXED) as compression:
            with tarfile.open(fileobj=compression, mode="w", format=tarfile.USTAR_FORMAT) as archive:
                for name, data in files.items():
                    item = tarfile.TarInfo("package/" + name)
                    item.size = len(data)
                    item.mode = 0o755 if name == "bench.mjs" else 0o644
                    item.mtime = FIXED
                    archive.addfile(item, BytesIO(data))
    return path


def build(output):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="grid904-clients-") as workspace:
        tmp = Path(workspace)
        stage = tmp / "release"
        stage.mkdir()
        for artifact in (wheel(tmp, stage), node_archive(stage)):
            data = artifact.read_bytes()
            dest = output / artifact.name
            if dest.is_symlink() or (dest.exists() and dest.read_bytes() != data):
                raise ValueError("Refusing to overwrite a changed artifact. Choose a clean destination.")
            dest.write_bytes(data)
            print(hashlib.sha256(data).hexdigest(), artifact.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
