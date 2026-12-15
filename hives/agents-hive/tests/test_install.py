"""Tests for install.py's per-harness rendering: for Codex an agent becomes one TOML file
whose prompt is developer_instructions, whatever characters the prompt holds; for Grok Build a
read-only agent gets readonly: true; for Antigravity an agent carries no tools list, and an
agent with one is warned about, as for Codex; for Devin, Kiro and Cline an agent's tools carry
over under the harness's own names, and for OpenCode the tools it lacks become deny rules.

Standard library only (Python 3.9 has no TOML parser, so the strings are checked by hand).
Run from the repo root:
  python3 -B -m unittest discover -s hives/agents-hive/tests
"""
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HIVE = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("agents_install", HIVE / "scripts" / "install.py")
install = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)


class CodexTomlTest(unittest.TestCase):
    def test_codex_reads_toml_agents_from_its_own_folder(self):
        tmpl, keys, fallback, fmt = install.agent_target("codex")
        self.assertEqual((tmpl, fmt, fallback), (".codex/agents/{name}.toml", "toml", None))
        self.assertNotIn("tools", keys)

    def test_an_agent_renders_its_prompt_as_developer_instructions(self):
        fm = {"description": 'Finds "where is X?"', "tools": "Read, Grep, Glob"}
        out = install.render_toml(fm, "Map the code.\nNever edit.\n", ["name", "description", "model"], "explore")
        self.assertEqual(out, 'name = "explore"\n'
                              'description = "Finds \\"where is X?\\""\n'
                              "developer_instructions = '''\nMap the code.\nNever edit.\n'''\n")

    def test_a_prompt_holding_triple_quotes_falls_back_to_a_basic_string(self):
        body = "Quote it like ''' this.\n"
        line = install.render_toml({}, body, ["name"], "x").splitlines()[1]
        self.assertEqual(line, "developer_instructions = " + json.dumps(body))

    def test_a_prompt_holding_control_characters_is_escaped(self):
        body = "bell\x07 delete\x7f return\r\n"
        value = install.toml_string(body)
        self.assertEqual(value, '"bell\\u0007 delete\\u007f return\\r\\n"')

    def test_an_agent_whose_tools_codex_cannot_enforce_is_warned_about(self):
        warning = install.unenforced({"tools": "Read, Grep, Glob"}, "codex")
        self.assertIn("in a Codex agent file;", warning)
        self.assertIn("--sandbox read-only", warning)
        self.assertIsNone(install.unenforced({"tools": "Read, Grep, Glob"}, "claude-code"))
        self.assertIsNone(install.unenforced({}, "codex"))

    def test_antigravity_agents_carry_no_tools_and_are_warned_about(self):
        tmpl, keys, fallback, fmt = install.agent_target("gemini-cli")
        self.assertEqual((tmpl, fmt, fallback), (".agents/agents/{name}.md", "markdown", None))
        out = install.render({"description": "d", "tools": "Read, Grep, Glob", "model": "sonnet"},
                             "Body.\n", keys, "explore")
        self.assertEqual(out, "---\nname: explore\ndescription: d\n---\n\nBody.\n")
        warning = install.unenforced({"tools": "Read, Grep, Glob"}, "gemini-cli")
        self.assertIn("write_file(*) and command(*)", warning)

    def test_the_shared_agents_folder_carries_no_tools_since_antigravity_reads_it(self):
        self.assertEqual(install.agent_target("agents")[:2], install.agent_target("gemini-cli")[:2])
        for fallback in ("databricks-genie-code", "snowflake-cortex-code"):
            tmpl, keys, via, fmt = install.agent_target(fallback)
            self.assertEqual((tmpl, via), (".agents/agents/{name}.md", "agents"))
            self.assertNotIn("tools", keys)
            self.assertNotIn("model", keys)
        self.assertIn("which Antigravity reads", install.unenforced({"tools": "Read"}, "agents"))

    def test_grok_build_agents_are_readonly_when_their_tools_cannot_write(self):
        tmpl, keys, fallback, fmt = install.agent_target("grok-build")
        self.assertIn("readonly", keys)
        out = install.render({"description": "d", "tools": "Read, Grep, Glob"}, "Body.\n", keys, "explore")
        self.assertIn("\nreadonly: true\n", out)
        self.assertNotIn("tools:", out)
        writer = install.render({"description": "d", "tools": "Read, Edit, Bash"}, "Body.\n", keys, "fixer")
        self.assertNotIn("readonly", writer)
        self.assertIsNone(install.readonly({"description": "no tools list"}))

    def test_grok_build_scoped_tools_and_delegates_are_possible_writers(self):
        keys = install.agent_target("grok-build")[1]
        for tool in ("Bash(git:*)", " Edit(src/*) ", "Task", "Agent",
                     " Task(explore) ", "AGENT(code-review)",
                     "mcp__github__create_pull_request", "MCP__FILESYSTEM__WRITE_FILE(path)",
                     "mcp__github__get_issue"):
            with self.subTest(tool=tool):
                fm = {"description": "d", "tools": f"Read, {tool}, Grep"}
                self.assertIsNone(install.readonly(fm))
                out = install.render(fm, "Body.\n", keys, "worker", "grok-build")
                self.assertNotIn("readonly:", out)
                self.assertNotIn("tools:", out)

    def test_grok_build_scoped_reads_stay_readonly_and_empty_lists_keep_defaults(self):
        keys = install.agent_target("grok-build")[1]
        for tools in ("Read, Grep, Glob", " read(src/*), GREP(pattern), Glob(**/*.py) "):
            with self.subTest(tools=tools):
                fm = {"tools": tools}
                self.assertEqual(install.readonly(fm), "true")
                self.assertIn("\nreadonly: true\n", install.render(fm, "Body.\n", keys, "reader", "grok-build"))
        for tools in ("", " , "):
            with self.subTest(tools=tools):
                self.assertIsNone(install.readonly({"tools": tools}))

    def test_devin_agents_carry_claude_code_tools_under_devin_names(self):
        tmpl, keys, fallback, fmt = install.agent_target("devin-desktop")
        self.assertEqual((tmpl, fmt, fallback), (".devin/agents/{name}.md", "markdown", None))
        out = install.render({"description": "d", "tools": "Read, Grep, Glob"}, "Body.\n", keys, "explore",
                             "devin-desktop")
        self.assertEqual(out, "---\nname: explore\ndescription: d\nallowed-tools: [read, grep, glob]\n---\n\nBody.\n")
        self.assertEqual(install.native_tools({"tools": "Read, Edit, Write, Bash"}, "devin-desktop"),
                         "[read, edit, exec]")
        self.assertIsNone(install.unenforced({"tools": "Read, Grep, Glob"}, "devin-desktop"))

    def test_a_tool_devin_has_no_name_for_keeps_mapped_tools_and_warns(self):
        fm = {"description": "d", "tools": "Read, WebFetch"}
        self.assertEqual(install.native_tools(fm, "devin-desktop"), "[read]")
        self.assertIn("allowed-tools: [read]\n", install.render(
            fm, "Body.\n", install.agent_target("devin-desktop")[1], "x", "devin-desktop"))
        self.assertIn("webfetch", install.unenforced(fm, "devin-desktop"))
        self.assertIn("by hand", install.unenforced(fm, "devin-desktop"))

    def test_kiro_agents_carry_claude_code_tools_under_kiro_categories(self):
        tmpl, keys, fallback, fmt = install.agent_target("kiro")
        self.assertEqual((tmpl, fmt, fallback), (".kiro/agents/{name}.md", "markdown", None))
        out = install.render({"description": "d", "tools": "Read, Grep, Glob"}, "Body.\n", keys, "explore", "kiro")
        self.assertEqual(out, "---\nname: explore\ndescription: d\ntools: [read]\n---\n\nBody.\n")
        self.assertEqual(install.native_tools({"tools": "Read, Edit, Write, Bash, WebFetch"}, "kiro"),
                         "[read, write, shell, web]")
        self.assertIsNone(install.unenforced({"tools": "Read, Grep, Glob"}, "kiro"))

    def test_a_tool_kiro_has_no_name_for_keeps_mapped_tools_and_warns(self):
        fm = {"description": "d", "tools": "Read, NotebookEdit"}
        self.assertEqual(install.native_tools(fm, "kiro"), "[read]")
        self.assertIn("tools: [read]\n", install.render(fm, "Body.\n", install.agent_target("kiro")[1], "x", "kiro"))
        self.assertIn("notebookedit", install.unenforced(fm, "kiro"))
        self.assertIn("by hand", install.unenforced(fm, "kiro"))

    def test_cline_agents_are_yaml_files_with_clinecore_tool_names(self):
        tmpl, keys, fallback, fmt = install.agent_target("cline")
        self.assertEqual((tmpl, fmt, fallback), (".cline/agents/{name}.yaml", "markdown", None))
        out = install.render({"description": "d", "tools": "Read, Grep, Glob"}, "Body.\n", keys, "explore", "cline")
        self.assertEqual(out, "---\nname: explore\ndescription: d\ntools: [read_files, search_codebase]\n---\n\nBody.\n")
        self.assertEqual(install.native_tools({"tools": "Read, Edit, Write, Bash"}, "cline"),
                         "[read_files, editor, apply_patch, run_commands]")
        self.assertIsNone(install.unenforced({"tools": "Read, Grep, Glob"}, "cline"))

    def test_a_tool_cline_has_no_name_for_keeps_mapped_tools_and_warns(self):
        fm = {"description": "d", "tools": "Read, WebSearch"}
        self.assertEqual(install.native_tools(fm, "cline"), "[read_files]")
        self.assertIn("tools: [read_files]\n", install.render(fm, "Body.\n", install.agent_target("cline")[1], "x", "cline"))
        self.assertIn("websearch", install.unenforced(fm, "cline"))
        self.assertIn("by hand", install.unenforced(fm, "cline"))

    def test_unmapped_tools_do_not_drop_writers_or_duplicate_native_names(self):
        for harness, expected in (("devin-desktop", "[read, edit, exec]"),
                                  ("kiro", "[read, write, shell]"),
                                  ("cline", "[read_files, editor, apply_patch, run_commands]")):
            with self.subTest(harness=harness):
                fm = {"tools": " Read, UnknownTool, Edit, Write, Bash, READ, OtherTool "}
                self.assertEqual(install.native_tools(fm, harness), expected)
                warning = install.unenforced(fm, harness)
                self.assertIn("unknowntool, othertool", warning)
                self.assertIn("leaves them out", warning)
                self.assertIn("by hand", warning)

    def test_no_tools_list_keeps_existing_inheritance_behavior(self):
        for harness in ("devin-desktop", "kiro", "cline"):
            for fm in ({}, {"tools": ""}, {"tools": " , "}):
                with self.subTest(harness=harness, fm=fm):
                    self.assertIsNone(install.native_tools(fm, harness))
                    self.assertIsNone(install.unenforced(fm, harness))

    def test_no_mapped_tools_refuses_rendering_instead_of_granting_default_tools(self):
        for harness in ("devin-desktop", "kiro", "cline"):
            with self.subTest(harness=harness):
                with self.assertRaisesRegex(ValueError, "no mapped tools.*unknowntool"):
                    install.render({"tools": "UnknownTool"}, "Body.\n",
                                   install.agent_target(harness)[1], "x", harness)

    def test_cli_refusal_preserves_existing_agent_file_even_in_dry_run(self):
        for harness in ("devin-desktop", "kiro", "cline"):
            for dry_run in (False, True):
                with self.subTest(harness=harness, dry_run=dry_run), tempfile.TemporaryDirectory() as tmp:
                    target = Path(tmp) / install.agent_target(harness)[0].format(name="x")
                    target.parent.mkdir(parents=True)
                    target.write_text("Existing restricted agent.\n")
                    argv = ["install.py", "--harness", harness, "--dir", tmp]
                    if dry_run:
                        argv.append("--dry-run")
                    with patch("sys.argv", argv), patch.object(install, "load_agents", return_value={
                        "x": ({"tools": "UnknownTool"}, "Body.\n")
                    }), contextlib.redirect_stderr(io.StringIO()) as err:
                        with self.assertRaises(SystemExit) as refused:
                            install.main()
                    self.assertEqual(refused.exception.code, 2)
                    self.assertIn("no mapped tools", err.getvalue())
                    self.assertIn("unknowntool", err.getvalue())
                    self.assertEqual(target.read_text(), "Existing restricted agent.\n")

    def test_cli_installs_only_mapped_tools_and_emits_the_warning(self):
        for harness, line in (("devin-desktop", "allowed-tools: [read]"),
                              ("kiro", "tools: [read]"), ("cline", "tools: [read_files]")):
            with self.subTest(harness=harness), tempfile.TemporaryDirectory() as tmp:
                with patch("sys.argv", ["install.py", "--harness", harness, "--dir", tmp]), \
                     patch.object(install, "load_agents", return_value={
                         "x": ({"tools": "Read, UnknownTool"}, "Body.\n")
                     }), contextlib.redirect_stderr(io.StringIO()) as err, \
                     contextlib.redirect_stdout(io.StringIO()):
                    install.main()
                target = Path(tmp) / install.agent_target(harness)[0].format(name="x")
                self.assertIn(line + "\n", target.read_text())
                self.assertNotIn("UnknownTool", target.read_text())
                self.assertIn(f"warning: {harness}: x:", err.getvalue())
                self.assertIn("unknowntool", err.getvalue())
                self.assertIn("by hand", err.getvalue())

    def test_opencode_agents_deny_the_actions_their_tools_lack(self):
        tmpl, keys, fallback, fmt = install.agent_target("opencode")
        self.assertEqual((tmpl, fmt, fallback), (".opencode/agents/{name}.md", "markdown", None))
        out = install.render({"description": "d", "tools": "Read, Grep, Glob"}, "Body.\n", keys, "explore", "opencode")
        self.assertTrue(out.startswith("---\ndescription: d\nmode: subagent\npermissions:\n"), out)
        for action in install.OPENCODE_GUARDED:
            self.assertIn(f'  - action: {action}\n    resource: "*"\n    effect: deny\n', out)
        self.assertNotIn("action: read", out)  # reads keep the session's defaults
        self.assertNotIn("name:", out)  # V2 takes the ID from the file name
        writer = install.native_tools({"tools": "Read, Edit, Bash"}, "opencode")
        self.assertNotIn("action: edit", writer)
        self.assertNotIn("action: shell", writer)
        self.assertIn("action: webfetch", writer)
        self.assertIsNone(install.unenforced({"tools": "Read, Grep, Glob"}, "opencode"))

    def test_an_opencode_agent_granted_every_guarded_action_gets_no_rules_or_warning(self):
        fm = {"description": "d", "tools": "Read, Edit, Bash, WebFetch, WebSearch, Task"}
        self.assertIsNone(install.native_tools(fm, "opencode"))
        self.assertIsNone(install.unenforced(fm, "opencode"))

    def test_a_tool_opencode_has_no_action_for_fails_closed_and_warns(self):
        # Without rules OpenCode allows every action, so an unmapped tool must not drop them.
        fm = {"description": "d", "tools": "Read, NotebookEdit"}
        out = install.render(fm, "Body.\n", install.agent_target("opencode")[1], "x", "opencode")
        for action in install.OPENCODE_GUARDED:
            self.assertIn(f"  - action: {action}\n", out)
        warning = install.unenforced(fm, "opencode")
        self.assertIn("no permission action for notebookedit", warning)
        self.assertIn("add an allow rule by hand", warning)

    def test_goose_agents_are_recipes_granting_only_the_tools_theirs_map_to(self):
        tmpl, keys, fallback, fmt = install.agent_target("goose")
        self.assertEqual((tmpl, fallback, fmt), (".goose/recipes/{name}.yaml", None, "recipe"))
        out = install.render_recipe({"description": "Finds — things", "tools": "Read, Grep, Glob"},
                                    "Line one.\n\nLine two.\n", keys, "explore")
        self.assertEqual(out, 'version: 1.0.0\ntitle: "explore"\ndescription: "Finds — things"\n'
                              "instructions: |\n  Line one.\n\n  Line two.\n"
                              "extensions:\n  - type: platform\n    name: developer\n"
                              "    available_tools: [tree, read_image]\n"
                              "  - type: platform\n    name: analyze\n")
        self.assertIn("not read them", install.unenforced({"tools": "Read, Grep, Glob"}, "goose"))
        writer = install.render_recipe({"description": "d", "tools": "Read, Edit, Write, Bash"},
                                       "Body.\n", keys, "fixer")
        self.assertIn("available_tools: [tree, read_image, edit, write, shell]", writer)
        self.assertIsNone(install.unenforced({"tools": "Read, Edit, Write, Bash"}, "goose"))

    def test_a_goose_agent_without_a_tools_list_inherits_and_an_unmapped_tool_fails_closed(self):
        keys = install.agent_target("goose")[1]
        self.assertNotIn("extensions", install.render_recipe({"description": "d"}, "B.\n", keys, "x"))
        out = install.render_recipe({"description": "d", "tools": "WebFetch"}, "B.\n", keys, "x")
        self.assertTrue(out.endswith("\nextensions: []\n"))
        self.assertIn("no tool for webfetch", install.unenforced({"tools": "WebFetch"}, "goose"))

    def test_claude_code_keeps_its_own_tool_names(self):
        out = install.render({"description": "d", "tools": "Read, Grep"}, "Body.\n",
                             install.agent_target("claude-code")[1], "explore", "claude-code")
        self.assertIn("\ntools: Read, Grep\n", out)

    def test_every_canonical_agent_renders(self):
        for name, (fm, body) in install.load_agents([]).items():
            out = install.render_toml(fm, body, ["name", "description", "model"], name)
            self.assertTrue(out.startswith(f'name = "{name}"\n'), name)
            self.assertIn("developer_instructions = '''\n", out)


class CarryingTest(unittest.TestCase):
    """Whether an agent's tools list reaches a harness as a limit the harness enforces itself,
    as plugins-hive's install approval reads it (#528)."""
    READER = {"tools": "Read, Grep, Glob"}

    def test_each_harness_carries_narrows_loses_or_leaves_it_unconfirmed(self):
        for harness, state in (("claude-code", "carried"), ("grok-build", "narrowed"), ("codex", "lost"),
                               ("github-copilot", "unconfirmed"), ("gemini-cli", "lost"), ("agents", "lost"),
                               ("databricks-genie-code", "lost"), ("kiro", "unconfirmed"),
                               ("devin-desktop", "unconfirmed"), ("cline", "unconfirmed"), ("opencode", "narrowed"),
                               ("goose", "narrowed")):
            with self.subTest(harness=harness):
                self.assertEqual(install.carrying(self.READER, harness)[0], state)

    def test_grok_builds_readonly_is_less_than_the_list(self):
        state, why = install.carrying(self.READER, "grok-build")
        self.assertEqual(state, "narrowed")
        self.assertIn("only readonly: true", why)
        self.assertIn("less than Read, Grep, Glob", why)
        self.assertEqual(install.carrying({"tools": "Read, Edit"}, "grok-build")[0], "lost")

    def test_a_list_a_harness_names_only_in_part_is_narrowed(self):
        state, why = install.carrying({"tools": "Read, NotebookEdit"}, "kiro")
        self.assertEqual(state, "narrowed")
        self.assertIn("notebookedit", why)

    def test_only_a_confirmed_harness_carries_a_list_in_its_own_names(self):
        state, why = install.carrying(self.READER, "kiro")
        self.assertEqual(state, "unconfirmed")
        self.assertIn("isn't established", why)

    def test_a_native_name_broader_than_the_list_is_narrowed(self):
        """Kiro's web grants web search as well as fetch, and its read grants Read with Grep."""
        for tools, wider in (("WebFetch", "websearch"), ("Grep, Glob", "read")):
            with self.subTest(tools=tools):
                state, why = install.carrying({"tools": tools}, "kiro")
                self.assertEqual(state, "narrowed")
                self.assertIn(f"also grant {wider}", why)

    def test_an_agent_without_a_tools_list_has_nothing_to_carry(self):
        for harness in ("claude-code", "grok-build", "codex"):
            self.assertEqual(install.carrying({}, harness)[0], "carried")

    def test_every_state_is_one_the_approval_knows(self):
        for name, (fm, _) in install.load_agents([]).items():
            for h in ("claude-code", "grok-build", "codex", "github-copilot", "opencode", "goose"):
                self.assertIn(install.carrying(fm, h)[0], install.STATES, (name, h))

    def test_report_prints_json_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = ["install.py", "--harness", "claude-code", "--harness", "grok-build", "--agent", "explore",
                    "--dir", tmp, "--report"]
            with patch("sys.argv", argv), contextlib.redirect_stdout(io.StringIO()) as out:
                install.main()
            self.assertEqual(list(Path(tmp).iterdir()), [])
        rows = json.loads(out.getvalue())
        self.assertEqual([(r["agent"], r["harness"], r["state"]) for r in rows],
                         [("explore", "claude-code", "carried"), ("explore", "grok-build", "narrowed")])

    def test_a_grok_build_install_warns_that_the_list_is_narrowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("sys.argv", ["install.py", "--harness", "grok-build", "--dir", tmp]), \
                 patch.object(install, "load_agents", return_value={"x": (dict(self.READER), "Body.\n")}), \
                 contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()):
                install.main()
        self.assertIn("warning: grok-build: x: its tools list is narrowed:", err.getvalue())


if __name__ == "__main__":
    unittest.main()
