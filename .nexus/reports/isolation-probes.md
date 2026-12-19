# Isolation probes

Probes used disposable files and a disposable local service. They did not test
the full NEXUS workflow or either app's complete security boundary.

- Windows MXC denied a sandboxed command write access to an unassigned file and
  permitted it to write an explicitly assigned file.
- A separate Codex CLI process launched inside MXC performed the same two-file
  test successfully. This did not test all built-in tools or external services.
- With network enabled, a sandboxed process reached a deliberately created
  localhost service. That host service successfully modified the file the
  sandboxed process was not permitted to write. This is an escape through a
  cooperating more-privileged service, not an MXC file-permission bypass.
- Enabling the Codex network proxy and configuring an OpenAI domain allowlist
  did not block a direct localhost connection in this MXC test; the host service
  again changed the unassigned file. Do not rely on this proxy configuration as
  the missing local-service boundary.
- Repeating that localhost test with network disabled did not connect or modify
  the file. This does not establish safe provider operation: provider calls
  normally require network, and the complete provider/IPC setup is unverified.
- Two independent disposable native AppContainer probes with `internetClient`
  found outbound provider connections worked and local loopback was blocked.
  One probe tested explicit per-file ACLs, unassigned writes and a default host
  named pipe. The independent follow-up additionally tested a child process,
  attempted creation, deletion, renaming and parent traversal, and launched the
  CLI `--help` commands. These tests are narrow: authenticated sessions, full
  process trees, all IPC channels and external relays remain unverified.
- In one disposable AppContainer, both CLI help commands ran and their output
  was verified. CLI login-status checks returned errors inside that container
  (Codex exit 2; Antigravity exit 1). This does not prove that no compatible
  authentication flow exists, but it means host sign-in cannot be assumed to
  work in that environment. No credentials were copied or exposed in the test.

Production dispatch remains blocked until an independently tested design closes
all relevant write channels, including MCP, localhost services and agent tools.
