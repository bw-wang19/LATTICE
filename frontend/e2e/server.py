"""An isolated offline API for browser checks; never writes the user's chat database."""

import os
import sys
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from lattice.api import create_app
from lattice.config import Settings


def offline_project(root: Path) -> Path:
    project = root / "研究样例"
    project.mkdir()
    # Keep both CLI discovery and the MCP worker inside this test environment.
    for key in list(os.environ):
        if key.startswith("LABFLOW_"):
            del os.environ[key]
    launchers = root / "bin"
    launchers.mkdir()
    source = (Path(__file__).parent / "fixtures" / "labflow_cli.py").read_text(encoding="utf-8")
    for name in ("codex", "claude", "claude-gemini"):
        command = launchers / name
        command.write_text(f"#!{sys.executable} -I\n{source}", encoding="utf-8")
        command.chmod(0o700)
        os.environ["LABFLOW_" + name.upper().replace("-", "_")] = str(command)
    os.environ.update(
        HOME=str(root),
        PATH=str(launchers),
        LABFLOW_HOME=str(root / "state"),
        XDG_CONFIG_HOME=str(root / "config"),
        ANTHROPIC_API_KEY="dummy",
    )
    return project


if __name__ == "__main__":
    with TemporaryDirectory(prefix="lattice-browser-") as temporary:
        root = Path(temporary)
        settings = Settings.model_validate({"storage": {"database_path": root / "browser.sqlite3"}})
        if find_spec("labflow") is None:
            app = create_app(settings=settings)
        else:
            app = create_app(settings=settings, labflow_projects=[offline_project(root)])
        uvicorn.run(app, host="127.0.0.1", port=8021)
