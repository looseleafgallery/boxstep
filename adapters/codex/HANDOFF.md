# Codex adapter handoff

Updated 2026-12-31T15:15Z.

- **BOX-40**. inspect_review reads the structured last message from an ephemeral read-only run. See core/test_review.py for the offline stand-in.

BOX-37. See README for operator setup. Run `python3 -m unittest adapters/codex/test_codex.py`
after building the consultation helper. The TUI integration test is
`host.test_host.HostTest.test_codex_launch_binding_and_restart`.

An isolated codex-cli 0.172.0-alpha.2 exec smoke test used a temporary home,
a loopback Responses stub and one-run trust for the vetted fixture hooks.
The request included the role marker. The live Boxstep writer matched the
CLI thread ID with the codex- prefix, the selected Git identity was observed,
and SessionEnd released the writer. No production launch supplies a trust
override. A shell tool in that environment could not start bubblewrap due
to a blocked NETLINK_ROUTE socket. Shell attribution and cross-harness
delivery were exercised using a stand-in executable. A real interactive
shell and live provider pairing remain to be tested.
