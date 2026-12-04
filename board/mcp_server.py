"""Codex stdio entry point. Install requirements-plugin.txt to enable this optional interface."""
import argparse
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from snapshot import snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    args = parser.parse_args()
    server = FastMCP("strategy-board", instructions="Read the dataset_mode and dates before interpreting returns.")

    @server.tool(annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False
    ))
    def strategy_board() -> dict:
        """Read the configured daily board with coverage, dates, constituents and settled paper returns."""
        return snapshot(args.project)

    server.run(transport="stdio")


if __name__ == "__main__":
    main()
