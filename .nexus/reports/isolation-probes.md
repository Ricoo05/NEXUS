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

Production dispatch remains blocked until an independently tested design closes
all relevant write channels, including MCP, localhost services and agent tools.
