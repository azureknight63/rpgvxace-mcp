"""MCP protocol tests, driving the server as a real subprocess over stdio."""

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE / "fixtures"))

from build_project import build  # noqa: E402


PROTOCOL_VERSION = "2025-06-18"


class ServerProcess:
    """A running rpgvxace-mcp server, spoken to in JSON-RPC over pipes."""

    def __init__(self, project: Path, extra_args: list[str] | None = None):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(HERE.parent / "src")
        env["PYTHONIOENCODING"] = "utf-8"
        self.process = subprocess.Popen(
            [sys.executable, "-m", "rpgvxace_mcp", str(project)] + (extra_args or []),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, text=True, encoding="utf-8", bufsize=1,
        )
        self._next_id = 0

    def request(self, method: str, params: dict | None = None) -> dict:
        self._next_id += 1
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method}
        if params is not None:
            message["params"] = params
        return self._round_trip(message)

    def notify(self, method: str, params: dict | None = None) -> None:
        message = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            message["params"] = params
        self._send(json.dumps(message))

    def send_raw(self, text: str) -> dict:
        self._send(text)
        return json.loads(self._readline())

    def _round_trip(self, message: dict) -> dict:
        self._send(json.dumps(message))
        return json.loads(self._readline())

    def _send(self, text: str) -> None:
        self.process.stdin.write(text + "\n")
        self.process.stdin.flush()

    def _readline(self) -> str:
        line = self.process.stdout.readline()
        if not line:
            raise AssertionError("server closed stdout; stderr:\n%s"
                                 % self.process.stderr.read())
        return line

    def close(self) -> tuple[int, str]:
        self.process.stdin.close()
        try:
            self.process.wait(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover
            self.process.kill()
        stderr = self.process.stderr.read()
        self.process.stdout.close()
        self.process.stderr.close()
        return self.process.returncode, stderr


class ServerPool:
    """Servers started ahead of the tests that will claim them.

    A server costs ~1.4 s to start (almost all of it importing the package)
    and every test here wants its own, with its own freshly built project,
    because most of them edit it. Started one at a time inside `setUp` that
    is 2.5 s a test, none of it spent on anything a test asserts.

    So `take` hands out a server that was already launched, and tops the
    queue back up -- `Popen` returns at once, so the next few start while
    this test runs, and on several cores they start in parallel. Nothing is
    shared: every test still gets a server nobody else has spoken to, over a
    project nobody else has touched. Only the *start* has moved earlier.

    `expected` says how many tests will claim each configuration, so the
    pool never starts a server nothing will use. Anything still waiting at
    exit is killed.
    """

    LOOKAHEAD = max(1, min(4, (os.cpu_count() or 2) - 1))

    def __init__(self):
        self.ready: dict[tuple, list] = {}
        self.expected: dict[tuple, int] = {}
        self.dirs: list[Path] = []
        self.primed = False
        atexit.register(self.shutdown)

    @staticmethod
    def key(engine: str, extra_args) -> tuple:
        return (engine, tuple(extra_args or ()))

    def _launch(self, key: tuple):
        engine, extra_args = key
        tmp = Path(tempfile.mkdtemp(prefix="rpgvxace-proto-")).resolve()
        self.dirs.append(tmp)
        project = tmp / "project"
        build(project, engine)
        return tmp, project, ServerProcess(project, list(extra_args))

    def take(self, engine: str = "vx_ace", extra_args=None):
        """(tmp, project, server) for one test, and start the next few."""
        key = self.key(engine, extra_args)
        if not self.primed:
            # Every other configuration gets one server now, so the first
            # test of each starts against a warm one rather than a cold one.
            self.primed = True
            for other, count in self.expected.items():
                if other != key and count > 0:
                    self.ready.setdefault(other, []).append(
                        self._launch(other))
        queue = self.ready.setdefault(key, [])
        claimed = queue.pop(0) if queue else self._launch(key)
        remaining = self.expected.get(key, 1) - 1
        self.expected[key] = remaining
        while len(queue) < min(self.LOOKAHEAD, remaining):
            queue.append(self._launch(key))
        return claimed

    def shutdown(self):
        for queue in self.ready.values():
            for _, _, server in queue:
                try:
                    server.process.kill()
                    server.process.wait(timeout=5)
                    for stream in (server.process.stdin, server.process.stdout,
                                   server.process.stderr):
                        stream.close()
                except (OSError, ValueError, subprocess.TimeoutExpired):
                    pass
            queue.clear()
        for directory in self.dirs:
            shutil.rmtree(directory, ignore_errors=True)


POOL = ServerPool()


def _expect(engine: str, extra_args, tests: int) -> None:
    """Declare how many tests will claim servers of one configuration."""
    key = ServerPool.key(engine, extra_args)
    POOL.expected[key] = POOL.expected.get(key, 0) + tests


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tmp, self.project, self.server = POOL.take()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(self._shutdown)
        self.initialize()

    def _shutdown(self):
        try:
            self.server.close()
        except (OSError, ValueError):
            pass

    def initialize(self) -> dict:
        response = self.server.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "test-client", "version": "1.0"},
        })
        self.server.notify("notifications/initialized")
        return response

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        return self.server.request("tools/call",
                                   {"name": name, "arguments": arguments or {}})

    def tool_payload(self, name: str, arguments: dict | None = None) -> dict:
        response = self.call_tool(name, arguments)
        result = response["result"]
        self.assertFalse(result.get("isError"), result)
        return json.loads(result["content"][0]["text"])


class TestHandshake(ProtocolTest):
    def test_initialize_reports_capabilities_and_instructions(self):
        result = self.initialize()["result"]
        self.assertEqual(result["protocolVersion"], PROTOCOL_VERSION)
        self.assertIn("tools", result["capabilities"])
        self.assertIn("resources", result["capabilities"])
        self.assertEqual(result["serverInfo"]["name"], "rpgvxace-mcp")
        self.assertIn("LAST page", result["instructions"])
        self.assertIn(str(self.project), result["instructions"])

    def test_older_protocol_version_is_honoured(self):
        response = self.server.request("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {}})
        self.assertEqual(response["result"]["protocolVersion"], "2024-11-05")

    def test_unknown_protocol_version_falls_back_to_ours(self):
        response = self.server.request("initialize", {
            "protocolVersion": "1999-01-01", "capabilities": {}})
        self.assertEqual(response["result"]["protocolVersion"], PROTOCOL_VERSION)

    def test_ping(self):
        self.assertEqual(self.server.request("ping")["result"], {})

    def test_notifications_get_no_response(self):
        # A notification must not produce output, so the next request's reply is
        # the very next line on stdout.
        self.server.notify("notifications/cancelled", {"requestId": 99})
        reply = self.server.request("ping")
        self.assertEqual(reply["result"], {})
        # Whose answer it is: a stray reply to the notification would be the
        # line read here, and `{}` is also what it would carry.
        self.assertEqual(reply["id"], self.server._next_id)


class TestToolsOverProtocol(ProtocolTest):
    def test_list_advertises_every_tool_with_a_schema(self):
        tools = self.server.request("tools/list")["result"]["tools"]
        names = {t["name"] for t in tools}
        # What the registry holds, read from it: a count typed here was
        # bumped by hand by every change that added a tool, and said nothing
        # about which tool was missing when it was wrong.
        import rpgvxace_mcp.server  # noqa: F401  (registers every tool)
        from rpgvxace_mcp.tools.registry import REGISTRY
        self.assertEqual(names, set(REGISTRY))
        self.assertEqual(len(tools), len(REGISTRY))
        self.assertGreaterEqual(len(tools), 20)
        self.assertIn("project_info", names)
        self.assertIn("event_edit", names)
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])
            self.assertIn("readOnlyHint", tool["annotations"])
        read_only = {t["name"]: t["annotations"]["readOnlyHint"] for t in tools}
        self.assertTrue(read_only["db_get"])
        self.assertFalse(read_only["db_edit"])

    def test_call_returns_json_text_content(self):
        info = self.tool_payload("project_info")
        self.assertEqual(info["engine"], "vx_ace")
        self.assertEqual(info["entry_counts"]["actors"], 2)

    def test_round_trip_edit_through_the_protocol(self):
        self.tool_payload("db_edit", {"table": "items", "ops": [
            {"op": "update", "id": 1, "patch": {"name": "Tonic", "price": 30}}]})
        listing = self.tool_payload("db_list", {"table": "items"})
        self.assertEqual(listing["entries"][0]["name"], "Tonic")

    def test_authoring_an_event_through_the_protocol(self):
        created = self.tool_payload("event_edit", {"map_id": 1, "ops": [{
            "op": "create", "x": 10, "y": 10, "name": "Guard",
            "commands": [
                {"text": "Halt! Who goes there?"},
                {"choices": ["A friend", "Nobody"],
                 "branches": [[{"switch": 2, "value": "on"}], [{"text": "Hmph."}]]},
            ],
        }]})
        event_id = created["applied"][0]["event_id"]
        events = self.tool_payload("event_get", {"map_id": 1, "event_ids": [event_id]})
        script = events["events"][0]["pages"][0]["script"]
        self.assertIn("Show Choices: A friend / Nobody", "\n".join(script))

    def test_tool_error_is_reported_in_the_result(self):
        response = self.call_tool("db_get", {"table": "actors", "id": 999})
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertEqual(payload["missing_ids"], [999])

        response = self.call_tool("db_list", {"table": "nope"})
        result = response["result"]
        self.assertTrue(result["isError"])
        # "unknown data table": `db_get` refuses through
        # `profile.data_file` now, which is the one place that message
        # is written.
        self.assertIn("unknown data table",
                      result["content"][0]["text"])

    def test_stale_file_error_tells_the_model_what_to_do(self):
        self.tool_payload("db_list", {"table": "items"})
        # Stand in for the RPG Maker editor saving the project.
        path = self.project / "Data" / "Items.rvdata2"
        path.write_bytes(path.read_bytes() + b"\x00")
        result = self.call_tool("db_edit", {"table": "items", "ops": [
            {"op": "update", "id": 1, "patch": {"price": 1}}]})["result"]
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        # The advice names the engine that is actually open.
        self.assertIn("the rpg maker vx ace editor rewrites", text.lower())
        self.assertIn("close the rpg maker editor", text.lower())
        self.assertIn("refresh", text)

    def test_unknown_tool_lists_the_available_ones(self):
        response = self.call_tool("make_game")
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("project_info", response["error"]["message"])


class TestResources(ProtocolTest):
    def test_list(self):
        resources = self.server.request("resources/list")["result"]["resources"]
        uris = {r["uri"] for r in resources}
        self.assertEqual(uris, {
            "rpgvxace://reference/data-format",
            "rpgvxace://reference/event-commands",
            "rpgvxace://guide/workflow",
            "rpgvxace://guide/map-building",
        })
        for resource in resources:
            self.assertEqual(resource["mimeType"], "text/markdown")
            self.assertTrue(resource["description"])

    def test_read_command_reference(self):
        result = self.server.request(
            "resources/read", {"uri": "rpgvxace://reference/event-commands"})["result"]
        text = result["contents"][0]["text"]
        self.assertIn("| 121 | Control Switches |", text)
        self.assertIn("Move route commands", text)
        # VX Ace additions belong in an Ace project's reference.
        self.assertIn("| 285 | Get Location Info |", text)

    def test_read_data_format(self):
        result = self.server.request(
            "resources/read", {"uri": "rpgvxace://reference/data-format"})["result"]
        text = result["contents"][0]["text"]
        self.assertIn("RPG Maker VX Ace data format", text)
        self.assertIn("RPG::Event::Page", text)
        self.assertIn("RPG::Tileset", text)
        self.assertIn("`Tilesets.rvdata2`", text)
        self.assertIn("region layer", text)
        self.assertIn("width x height x 4", text)


class TestResourcesForVX(unittest.TestCase):
    """The documents are generated for the engine that is actually open."""

    def setUp(self):
        tmp, _, self.server = POOL.take("vx")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.addCleanup(self.server.close)
        self.server.request("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                           "capabilities": {}})
        self.server.notify("notifications/initialized")

    def read(self, uri: str) -> str:
        return self.server.request(
            "resources/read", {"uri": uri})["result"]["contents"][0]["text"]

    def test_data_format_describes_vx(self):
        text = self.read("rpgvxace://reference/data-format")
        self.assertIn("RPG Maker VX data format", text)
        self.assertIn("no `Tilesets` file", text)
        self.assertIn("Areas.rvdata", text)
        self.assertIn("width x height x 3", text)
        self.assertNotIn("RPG::Tileset\n", text)

    def test_command_reference_omits_ace_additions(self):
        text = self.read("rpgvxace://reference/event-commands")
        self.assertIn("| 136 | Change Encounter |", text)
        self.assertNotIn("| 285 |", text)
        self.assertNotIn("| 137 |", text)

    def test_read_unknown_resource(self):
        response = self.server.request("resources/read", {"uri": "rpgvxace://nope"})
        self.assertEqual(response["error"]["code"], -32602)


class TestResourcesForXP(TestResourcesForVX):
    """An XP project starts the server with no flag, and is described as XP."""

    def setUp(self):
        tmp, _, self.server = POOL.take("xp")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.addCleanup(self.server.close)
        self.server.request("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                           "capabilities": {}})
        self.server.notify("notifications/initialized")

    def test_data_format_describes_vx(self):
        text = self.read("rpgvxace://reference/data-format")
        self.assertIn("RPG Maker XP data format", text)
        self.assertIn("`Tilesets.rxdata`", text)
        self.assertIn("autotile_names", text)
        self.assertIn("width x height x 3", text)
        self.assertNotIn("Areas.rxdata", text)

    def test_command_reference_omits_ace_additions(self):
        text = self.read("rpgvxace://reference/event-commands")
        self.assertIn("| 106 | Wait |", text)
        self.assertIn("| 209 | Set Move Route |", text)
        self.assertNotIn("| 285 |", text)
        self.assertNotIn("| 230 |", text)


class TestTransport(ProtocolTest):
    def test_invalid_json_is_reported_and_the_session_survives(self):
        response = self.server.send_raw("{not json")
        self.assertEqual(response["error"]["code"], -32700)
        self.assertEqual(self.server.request("ping")["result"], {})

    def test_unknown_method(self):
        response = self.server.request("dance")
        self.assertEqual(response["error"]["code"], -32601)

    def test_batches_are_answered_as_a_batch(self):
        payload = json.dumps([
            {"jsonrpc": "2.0", "id": 101, "method": "ping"},
            {"jsonrpc": "2.0", "id": 102, "method": "ping"},
        ])
        responses = self.server.send_raw(payload)
        self.assertEqual([r["id"] for r in responses], [101, 102])

    def test_stdout_carries_only_protocol_messages(self):
        self.server.request("tools/list")
        code, stderr = self.server.close()
        self.assertEqual(code, 0)
        # The startup banner belongs on stderr, never on the protocol stream.
        self.assertIn("rpgvxace-mcp", stderr)

    def test_unicode_survives_the_pipe(self):
        self.tool_payload("db_edit", {"table": "items", "ops": [
            {"op": "update", "id": 1, "patch": {"name": "Café Crème"}}]})
        listing = self.tool_payload("db_list", {"table": "items"})
        self.assertEqual(listing["entries"][0]["name"], "Café Crème")


class TestReadOnlyServer(unittest.TestCase):
    def test_read_only_flag_refuses_writes(self):
        tmp, _, server = POOL.take("vx_ace", ["--read-only"])
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        self.addCleanup(server.close)
        server.request("initialize", {"protocolVersion": PROTOCOL_VERSION,
                                      "capabilities": {}})
        server.notify("notifications/initialized")
        result = server.request("tools/call", {
            "name": "db_edit",
            "arguments": {"table": "items",
                          "ops": [{"op": "update", "id": 1, "patch": {"price": 1}}]},
        })["result"]
        self.assertTrue(result["isError"])
        self.assertIn("--read-only", result["content"][0]["text"])


class TestStartupFailures(unittest.TestCase):
    # Both servers are launched together in `setUpClass`, because each costs
    # a full interpreter start and neither depends on the other.
    ARGS = {"missing": (), "nonexistent": (str(HERE / "no-such-project"),)}

    @classmethod
    def setUpClass(cls):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(HERE.parent / "src")
        cls.running = {
            name: subprocess.Popen(
                [sys.executable, "-m", "rpgvxace_mcp", *args],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=env, text=True)
            for name, args in cls.ARGS.items()}
        cls.finished = {}

    @classmethod
    def tearDownClass(cls):
        for process in cls.running.values():
            if process.poll() is None:
                process.kill()
            process.communicate()

    def run_server(self, *args: str) -> subprocess.CompletedProcess:
        name = next(n for n, a in self.ARGS.items() if a == args)
        if name not in self.finished:
            out, err = self.running[name].communicate(input="", timeout=60)
            self.finished[name] = subprocess.CompletedProcess(
                args, self.running[name].returncode, out, err)
        return self.finished[name]

    def test_missing_project_argument(self):
        result = self.run_server()
        self.assertEqual(result.returncode, 2)
        self.assertIn("pass the project folder", result.stderr)

    def test_nonexistent_directory(self):
        result = self.run_server(str(HERE / "no-such-project"))
        self.assertEqual(result.returncode, 1)
        self.assertIn("no such directory", result.stderr)


class TestTransportHardening(unittest.TestCase):
    """A stdio server reads from a pipe it does not control.

    These start a server WITHOUT the handshake, because most of what they
    check happens before or instead of it.
    """

    def setUp(self):
        self.tmp, self.project, self.server = POOL.take()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(self._shutdown)

    def _shutdown(self):
        try:
            self.server.close()
        except (OSError, ValueError):
            pass

    def handshake(self):
        self.server.request("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"}})

    def test_tools_are_refused_before_initialize(self):
        """Serving a call before the handshake lets a client skip protocol
        version negotiation entirely."""
        response = self.server.request("tools/call",
                                       {"name": "project_info", "arguments": {}})
        self.assertIn("error", response)
        self.assertIn("initialize", response["error"]["message"])
        # ping is answered, so a client can check liveness first.
        self.assertIn("result", self.server.request("ping"))
        self.handshake()
        self.assertIn("result", self.server.request("tools/list"))

    def test_positional_params_are_invalid_params_not_internal_error(self):
        """A malformed request must not be reported as a broken server."""
        self.handshake()
        response = self.server.send_raw(json.dumps({
            "jsonrpc": "2.0", "id": 9, "method": "tools/call",
            "params": [{"name": "project_info"}]}))
        self.assertEqual(response["error"]["code"], -32602)
        self.assertIn("object", response["error"]["message"])

    def test_a_forwarded_response_is_not_answered(self):
        """Answering a response would land in the client's own pending table."""
        self.handshake()
        self.server.notify("notifications/initialized")
        self.server._send(json.dumps(
            {"jsonrpc": "2.0", "id": 7, "result": {}}))
        # Nothing was written for it, so the next request's reply is the next
        # thing on the pipe.
        self.assertEqual(self.server.request("ping")["id"], 2)

    def test_an_empty_batch_is_answered(self):
        self.handshake()
        response = self.server.send_raw("[]")
        self.assertEqual(response["error"]["code"], -32600)

    def test_a_batch_of_non_objects_is_answered(self):
        """Dropping them silently leaves the client waiting forever."""
        self.handshake()
        responses = self.server.send_raw("[1, 2, 3]")
        self.assertEqual(len(responses), 3)
        for entry in responses:
            self.assertEqual(entry["error"]["code"], -32600)

    def test_an_oversized_batch_is_refused(self):
        self.handshake()
        batch = [{"jsonrpc": "2.0", "id": i, "method": "ping"}
                 for i in range(200)]
        response = self.server.send_raw(json.dumps(batch))
        self.assertEqual(response["error"]["code"], -32600)
        self.assertIn("at most", response["error"]["message"])

    def test_an_oversized_line_is_discarded_without_being_parsed(self):
        """The cap has to apply before the line is held in memory, and the
        rest of the line must be dropped so the next one still parses."""
        self.handshake()
        huge = '{"jsonrpc": "2.0", "id": 1, "method": "ping", "pad": "'
        self.server.process.stdin.write(huge)
        # Written without a newline, in pieces, the way a hostile client would.
        for _ in range(40):
            self.server.process.stdin.write("A" * (1024 * 1024))
        self.server.process.stdin.write('"}\n')
        self.server.process.stdin.flush()
        response = json.loads(self.server._readline())
        self.assertEqual(response["error"]["code"], -32600)
        self.assertIn("discarded unread", response["error"]["message"])
        # The session survived and the framing is still aligned.
        self.assertIn("result", self.server.request("ping"))

    def test_a_rejected_method_is_not_echoed_in_full(self):
        """A long string is sliced before it is quoted.

        Asserted at 160 rather than 400, which is what makes this hold
        `MAX_ECHO_CHARS` rather than something else: `brief`'s bounded
        `repr` caps a 5,000-character string at about 200 on its own, so a
        limit of 400 passed with `MAX_ECHO_CHARS` set to 32 MB and the
        guard on it came back VACUOUS. The cap here tightens 200 to 143,
        and 160 is the figure that can tell the two apart.
        """
        self.handshake()
        response = self.server.send_raw(json.dumps(
            {"jsonrpc": "2.0", "id": 3, "method": "x" * 5000}))
        self.assertLess(len(response["error"]["message"]), 160)

    def test_a_rejected_non_string_is_not_echoed_in_full(self):
        """And anything else is capped after it: a params object is not a
        string, so it takes the other path through the same helper."""
        self.handshake()
        response = self.server.send_raw(json.dumps(
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": list(range(5000))}))
        # 160, for the reason the sibling above records.
        self.assertLess(len(response["error"]["message"]), 160)

# Counted from the classes rather than typed, so a new test is expected too.
_loader = unittest.TestLoader()
_expect("vx_ace", None, sum(
    len(_loader.getTestCaseNames(cls))
    for cls in (TestHandshake, TestToolsOverProtocol, TestResources,
                TestTransport, TestTransportHardening)))
_expect("vx", None, len(_loader.getTestCaseNames(TestResourcesForVX)))
_expect("xp", None, len(_loader.getTestCaseNames(TestResourcesForXP)))
_expect("vx_ace", ["--read-only"],
        len(_loader.getTestCaseNames(TestReadOnlyServer)))


if __name__ == "__main__":
    unittest.main()
