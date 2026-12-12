"""Build one portable CLI + web wheel from the sibling frontend build."""

import shutil
import subprocess
import tempfile
from pathlib import Path


def build():
    root = Path(__file__).resolve().parent
    frontend = root.parent / "frontend" / "dist"
    if not (frontend / "index.html").is_file():
        raise SystemExit("Run npm run build in frontend first.")
    with tempfile.TemporaryDirectory(prefix="labflow-wheel-") as tmp:
        stage = Path(tmp)
        for name in ("pyproject.toml", "README.md"):
            shutil.copyfile(root / name, stage / name)
        package = stage / "src" / "labflow"
        package.mkdir(parents=True)
        for module in (root / "src" / "labflow").glob("*.py"):
            shutil.copyfile(module, package / module.name)
        shutil.copytree(frontend, package / "static")
        subprocess.run(
            ["uv", "build", "--wheel", "--out-dir", str(root / "dist")], cwd=stage, check=True
        )


if __name__ == "__main__":
    build()
