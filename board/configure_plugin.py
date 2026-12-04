"""Prepare a local Codex marketplace for the Python interpreter running this script."""
import argparse
import importlib.util
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

SOURCE = Path(__file__).resolve().parent
MARKETPLACE_NAME = "how-to-be-rich-board"


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def configure(destination, project=None):
    destination = destination.expanduser().resolve()
    if destination.exists():
        raise ValueError("Choose a new destination directory.")
    if project:
        project = Path(project).expanduser().resolve()
        if not (project / "outputs" / "主策略模拟盘").is_dir() and not (project / "watchlist-board.json").is_file():
            raise ValueError("The project must contain watchlist-board.json or outputs/主策略模拟盘.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as temporary:
        stage = Path(temporary) / "marketplace"
        plugin = stage / "plugin"
        shutil.copytree(SOURCE / "plugin", plugin)
        runtime = plugin / "runtime"
        shutil.copytree(SOURCE / "web", runtime / "web")
        for name in ("strategy_board.py", "snapshot.py", "server.py", "mcp_server.py", "demo.json"):
            shutil.copyfile(SOURCE / name, runtime / name)
        if project:
            write_json(runtime / "settings.json", {"project": str(project)})
        entry = destination / "plugin" / "runtime" / "mcp_server.py"
        write_json(plugin / "mcp.json", {"mcpServers": {"daily-board": {
            "command": sys.executable, "args": ["-B", "-X", "utf8", str(entry)]
        }}})
        write_json(stage / ".agents" / "plugins" / "marketplace.json", {
            "name": MARKETPLACE_NAME,
            "interface": {"displayName": "How to be Rich · Strategy Board"},
            "plugins": [{"name": "strategy-board", "source": {"source": "local", "path": "./plugin"},
                         "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                         "category": "Productivity"}],
        })
        stage.rename(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New, persistent directory outside the public source tree")
    parser.add_argument("--project", type=Path, help="Optional local project containing outputs/")
    args = parser.parse_args()
    if importlib.util.find_spec("mcp") is None:
        parser.error("Install requirements-plugin.txt with this Python interpreter first.")
    try:
        print(configure(args.destination, args.project))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
