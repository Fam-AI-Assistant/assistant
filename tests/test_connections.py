# Copyright (C) 2026 Project Maintainers
# SPDX-License-Identifier: AGPL-3.0-or-later
"""The mail and calendar check: it only looks at which of the owner's Claude
account connectors came up, says nothing to any model, and never raises."""
import asyncio
import os
import tempfile
import unittest
from unittest import mock

from tests import fence  # noqa: F401 (first: it moves the assistant off its real folder)

from assistant import config, connections

GMAIL, CAL = connections.NAMES["mail"], connections.NAMES["calendar"]


class FakeClaude:
    """Claude Code, answering get_mcp_status from a list of snapshots."""
    made: list = []

    def __init__(self, snapshots):
        self.snapshots, self.asked, self.closed, self.queries = list(snapshots), 0, False, []
        FakeClaude.made.append(self)

    async def connect(self):
        pass

    async def get_mcp_status(self):
        self.asked += 1
        snap = self.snapshots.pop(0) if len(self.snapshots) > 1 else self.snapshots[0]
        return {"mcpServers": [{"name": k, "status": v} for k, v in snap.items()]}

    async def query(self, *a, **k):         # never called: nothing is said to a model
        self.queries.append(a)

    async def disconnect(self):
        self.closed = True


class Check(unittest.TestCase):
    def setUp(self):
        FakeClaude.made = []
        cli = tempfile.NamedTemporaryFile(delete=False)
        self.addCleanup(os.unlink, cli.name)
        p = mock.patch.object(config, "load", return_value={**config.load(), "cli_path": cli.name})
        p.start()
        self.addCleanup(p.stop)
        s = mock.patch.object(asyncio, "sleep", new=mock.AsyncMock())
        s.start()
        self.addCleanup(s.stop)

    def run_with(self, *snapshots, wait_s=20):
        with mock.patch.object(connections, "_client", side_effect=lambda cli, notes: FakeClaude(snapshots)):
            return connections.check(wait_s)

    def test_both_connected(self):
        got = self.run_with({}, {"claude.ai Claude Docs": "connected", GMAIL: "pending", CAL: "pending"},
                            {GMAIL: "connected", CAL: "connected"})
        self.assertEqual(got, {"mail": connections.CONNECTED, "calendar": connections.CONNECTED})
        self.assertTrue(FakeClaude.made[0].closed)
        self.assertEqual(FakeClaude.made[0].queries, [])

    def test_waits_while_they_are_still_coming_up(self):
        got = self.run_with({}, {}, {GMAIL: "pending"}, {GMAIL: "connected", CAL: "connected"})
        self.assertEqual(got["mail"], connections.CONNECTED)
        self.assertEqual(FakeClaude.made[0].asked, 4)

    def test_not_in_the_account_once_others_are_up(self):
        got = self.run_with({}, {"claude.ai Google Drive": "connected", GMAIL: "needs-auth"})
        self.assertEqual(got, {"mail": connections.SIGN_IN, "calendar": connections.NOT_CONNECTED})
        self.assertEqual(FakeClaude.made[0].asked, 2)

    def test_failed_and_slow(self):
        clock = iter(range(0, 1000, 5))
        with mock.patch.object(connections, "_client", side_effect=lambda cli, notes: FakeClaude([{GMAIL: "failed",
                                                                                          CAL: "pending"}])):
            got = asyncio.run(connections._check(20, now=lambda: next(clock)))
        self.assertEqual(got, {"mail": connections.BROKEN, "calendar": connections.SLOW})

    def test_no_connectors_at_all(self):
        clock = iter(range(0, 1000, 5))
        with mock.patch.object(connections, "_client", side_effect=lambda cli, notes: FakeClaude([{}])):
            got = asyncio.run(connections._check(20, now=lambda: next(clock)))
        self.assertEqual(got, dict.fromkeys(connections.NAMES, connections.NOT_CONNECTED))

    def test_never_raises(self):
        with mock.patch.object(connections, "_client", side_effect=RuntimeError("boom")):
            self.assertEqual(connections.check(), dict.fromkeys(connections.NAMES, connections.UNKNOWN))

    def test_a_connection_that_fails_or_hangs_partway_is_still_closed(self):
        async def fails():
            raise OSError("it stopped")

        async def hangs():
            await asyncio.Event().wait()
        for connect in (fails, hangs):
            claude = FakeClaude([{}])
            claude.connect = connect
            with mock.patch.object(connections, "_client", return_value=claude), \
                    mock.patch.object(connections, "CONNECT_S", 0.05):
                self.assertEqual(connections.check(), dict.fromkeys(connections.NAMES, connections.UNKNOWN))
            self.assertTrue(claude.closed, connect.__name__)               # no Claude Code left running

    def test_no_claude_code(self):
        with mock.patch.object(config, "load", return_value={**config.load(), "cli_path": "/nowhere/claude"}), \
                mock.patch.object(connections, "_client") as made:
            self.assertEqual(connections.check(), dict.fromkeys(connections.NAMES, connections.UNKNOWN))
        made.assert_not_called()

    def test_its_own_claude_code_has_nothing_but_the_account(self):
        made = {}

        class Options:
            def __init__(self, **kw):
                made.update(kw)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-token"}), \
                mock.patch("claude_agent_sdk.ClaudeAgentOptions", Options), \
                mock.patch("claude_agent_sdk.ClaudeSDKClient", lambda o: o):
            notes = tempfile.mkdtemp(prefix="notes-")
            self.addCleanup(os.rmdir, notes)
            connections._client("/nowhere/claude", notes)
            self.assertNotIn("ANTHROPIC_API_KEY", os.environ)          # the owner's plan, never a key's
        # Started as the Mac's conversation is: in the notes folder, with only its own settings.
        self.assertEqual((made["cwd"], made["setting_sources"]), (notes, ["project"]))
        self.assertEqual((made["tools"], made["mcp_servers"]), ([], {}))
        self.assertFalse(made["strict_mcp_config"])
        self.assertNotIn("ENABLE_CLAUDEAI_MCP_SERVERS", made["env"])
        self.assertNotIn("permission_mode", made)

    def test_no_notes_folder_yet_uses_a_private_one(self):
        made = {}
        with mock.patch("claude_agent_sdk.ClaudeAgentOptions", lambda **kw: made.update(kw)), \
                mock.patch("claude_agent_sdk.ClaudeSDKClient", lambda o: o):
            connections._client("/nowhere/claude", "/nowhere/notes")
        self.assertEqual(made["cwd"], str(connections.private_logs.HOME / "connections"))

    def test_switched_off_on_this_mac_is_not_sent_to_claude_ai(self):
        got = self.run_with({GMAIL: "disabled", CAL: "connected"})
        self.assertEqual(got["mail"], connections.SWITCHED_OFF)
        self.assertIn("/mcp", connections.describe(got)[0])

    def test_what_the_owner_is_told(self):
        said = connections.describe({"mail": connections.CONNECTED, "calendar": connections.NOT_CONNECTED})
        self.assertEqual(said, ["Your mail: connected.", "Your calendar: not connected to your Claude account."])
        self.assertIn("Settings, then Connectors", connections.HOW)


if __name__ == "__main__":
    unittest.main()
