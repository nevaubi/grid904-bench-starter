"""Copy the practice instructions into a chosen workspace. Existing files are preserved."""
import argparse
from pathlib import Path
from shutil import copyfileobj

TARGETS = {"codex": ".agents/skills", "claude": ".claude/skills", "openclaw": "skills"}
SOURCE = Path(__file__).resolve().parent / "skills/grid904-practice/SKILL.md"


def install(target, root):
    root = Path(root).expanduser().resolve(strict=True)
    directory = root / TARGETS[target] / "grid904-practice"
    if not directory.resolve().is_relative_to(root):
        raise ValueError("Refusing a destination outside the selected workspace")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "SKILL.md"
    if path.resolve() == SOURCE:
        return path
    with SOURCE.open("rb") as src, path.open("xb") as dest:
        copyfileobj(src, dest)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=TARGETS)
    parser.add_argument("workspace", type=Path, help="Existing workspace or repository root")
    opts = parser.parse_args()
    try:
        print("Practice skill available at", install(opts.target, opts.workspace))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"Could not install skill. {exc}\n")
