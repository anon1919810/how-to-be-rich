import asyncio
from contextlib import contextmanager
import http.client
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from configure_plugin import configure
from make_demo import demo_snapshot, make_project
from server import make_server
from snapshot import snapshot


@contextmanager
def running_server(project):
    with make_server(0, project) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            worker.join()


def request(port, method, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path)
        result = conn.getresponse()
        return result.status, result.read()
    finally:
        conn.close()


class InterfaceTests(unittest.TestCase):
    def test_demo_is_reproducible_and_labeled(self):
        with TemporaryDirectory() as temp:
            project = Path(temp)
            make_project(project)
            self.assertEqual(snapshot(), demo_snapshot(project))
        data = snapshot()
        self.assertEqual(data["dataset_mode"], "demo")
        self.assertEqual(data["coverage"]["available"], 3)
        self.assertEqual(data["coverage"]["total"], 4)
        self.assertAlmostEqual(data["plan"]["day_return"], 0.004825)
        self.assertAlmostEqual(data["account"]["day_return"], 10060 / 10020 - 1)

    def test_http_demo_and_local_outputs(self):
        with running_server(None) as port:
            self.assertEqual(json.loads(request(port, "GET", "/api/strategy-board")[1]), snapshot())
            for route in ("/", "/app.js", "/board.css"):
                self.assertEqual(request(port, "GET", route)[0], 200)
            self.assertEqual(request(port, "GET", "/demo.json")[0], 404)
            self.assertEqual(request(port, "POST", "/api/strategy-board")[0], 501)
        with TemporaryDirectory() as temp:
            project = Path(temp)
            with running_server(project) as port:
                self.assertEqual(request(port, "GET", "/api/strategy-board")[0], 503)
                make_project(project)
                status, body = request(port, "GET", "/api/strategy-board")
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["dataset_mode"], "local")
                self.assertEqual(json.loads(body)["account"]["equity_yuan"], 10060)

    def test_generated_marketplace_paths_and_config(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            make_project(root)
            marketplace = configure(root / "my marketplace", project=root)
            entry = json.loads((marketplace / ".agents/plugins/marketplace.json").read_bytes())["plugins"][0]
            plugin = marketplace / entry["source"]["path"]
            manifest = json.loads((plugin / ".codex-plugin/plugin.json").read_bytes())
            config = json.loads((plugin / manifest["mcpServers"]).read_bytes())["mcpServers"]["daily-board"]
            self.assertTrue(Path(config["command"]).is_file())
            self.assertTrue(Path(config["args"][-1]).is_file())
            self.assertEqual(json.loads((plugin / "runtime/settings.json").read_bytes())["project"], str(root))
            self.assertTrue((plugin / manifest["skills"] / "daily-board/SKILL.md").is_file())
            with self.assertRaises(ValueError):
                configure(marketplace)

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "requires optional requirements-plugin.txt")
    def test_generated_stdio_tool(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        async def call(config):
            async with stdio_client(StdioServerParameters(**config)) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    published = (await session.list_tools()).tools
                    self.assertEqual([tool.name for tool in published], ["strategy_board"])
                    self.assertTrue(published[0].annotations.readOnlyHint)
                    result = await session.call_tool("strategy_board", {})
                    self.assertFalse(result.isError)
                    self.assertEqual(json.loads(result.content[0].text), snapshot())

        with TemporaryDirectory() as temp:
            marketplace = configure(Path(temp) / "example")
            config = json.loads((marketplace / "plugin/mcp.json").read_bytes())
            asyncio.run(call(config["mcpServers"]["daily-board"]))
