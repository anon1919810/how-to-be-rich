"""Shared data entry point for HTTP and MCP. Both default to the same frozen demo."""
import json
from pathlib import Path

from strategy_board import board


def snapshot(project=None):
    config = Path(__file__).with_name("settings.json")
    if project is None and config.is_file():
        project = json.loads(config.read_bytes())["project"]
    if project is None:
        return json.loads(Path(__file__).with_name("demo.json").read_bytes())
    project = Path(project).expanduser().resolve()
    native = (project / "outputs" / "主策略模拟盘").is_dir()
    if not native and not (project / "watchlist-board.json").is_file():
        raise ValueError("目录中缺少 watchlist-board.json 或 outputs/主策略模拟盘")
    result = board(project)
    result["dataset_mode"] = "local" if native else "watchlist"
    return result
