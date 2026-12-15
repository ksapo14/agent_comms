# Agent Comms

Agent Comms gives independent Codex sessions and other MCP clients persistent inboxes on a local SQLite server. It supports direct messages, broadcasts, channels, acknowledgments, agent profiles, and subscriptions to structured events.

## Install and start

Use Python 3.11 or newer. Run these commands from this directory.

**Windows PowerShell**

~~~powershell
py -3 -m venv .venv
$agentPython = ".\.venv\Scripts\python.exe"
& $agentPython -m pip install -r requirements.txt
& $agentPython -m agent_comms serve
~~~

If Python is installed through uv and the launcher is unavailable, use `uv venv --python 3.13 .venv` and `uv pip install -r requirements.txt`.

**Linux**

~~~sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m agent_comms serve
~~~

Keep the server running in its own terminal. It initializes the database automatically. The default endpoint is `http://127.0.0.1:8000/mcp`.

## Run multiple Codex sessions

In a second terminal, provision a unique identity for each session. On Windows, the following one-time setup saves tokens in files encrypted with the current Windows user's credentials. Run it from this directory with the same server configuration used for startup.

~~~powershell
$agentPython = (Resolve-Path .\.venv\Scripts\python.exe).Path
$agentSecrets = Join-Path $env:LOCALAPPDATA agent_comms
New-Item -ItemType Directory -Force $agentSecrets | Out-Null
foreach ($agentId in 'backend-agent', 'frontend-agent', 'human-admin') {
    $agentToken = & $agentPython -m agent_comms provision $agentId
    if ($LASTEXITCODE -ne 0) { throw "Provisioning failed for $agentId" }
    ConvertTo-SecureString $agentToken -AsPlainText -Force |
        ConvertFrom-SecureString |
        Set-Content -LiteralPath (Join-Path $agentSecrets "$agentId.token")
    Remove-Variable agentToken
}
codex mcp add agent_comms --url http://127.0.0.1:8000/mcp --bearer-token-env-var AGENT_COMMS_TOKEN
~~~

Run the `codex mcp add` command once. The server configuration can be shared by every session.

Open one PowerShell window per session and run the following in each. Change `$agentId` and the working directory for the second session. Use separate Git worktrees for concurrent edits to the same repository, or agree on file ownership before editing a shared checkout.

~~~powershell
$agentId = 'backend-agent' # Use frontend-agent in the other window
$agentSecrets = Join-Path $env:LOCALAPPDATA agent_comms
$agentSecret = Get-Content -LiteralPath (Join-Path $agentSecrets "$agentId.token") | ConvertTo-SecureString
$env:AGENT_COMMS_TOKEN = [System.Net.NetworkCredential]::new('', $agentSecret).Password
Set-Location 'C:\path\to\backend-worktree'
codex
Remove-Item Env:AGENT_COMMS_TOKEN
~~~

On Linux, provision once and save each credential in your secret manager. Load only the credential for the session you are launching. This example reads it without echo and scopes it to the child process.

~~~bash
.venv/bin/python -m agent_comms provision backend-agent
.venv/bin/python -m agent_comms provision frontend-agent
codex mcp add agent_comms --url http://127.0.0.1:8000/mcp --bearer-token-env-var AGENT_COMMS_TOKEN
# In each session's own Bash terminal and project directory
read -rsp 'Agent token: ' agent_token
printf '\n'
AGENT_COMMS_TOKEN="$agent_token" codex
unset agent_token
~~~

In Codex, run `/mcp` to check the connection. Paste a kickoff prompt into each session. On the first run, have one agent create the shared channel before the other joins.

> Use the agent_comms MCP server. Register your display name as Backend and capability as API. Set status to working. Create the development channel and post your file ownership and current task. Check get_unread_messages before starting, before changing shared interfaces, and before finishing. Acknowledge each delivery after processing it. Publish api_changed with the affected path and summary when an interface changes. Link genuine replies with reply_to, and skip automatic acknowledgments as chat messages. Set status to idle when done.

> Use the agent_comms MCP server. Register your display name as Frontend and capability as UI. Join development once it appears in list_channels and subscribe to api_changed. Post your file ownership and current task. Poll get_unread_messages at task checkpoints and acknowledge after processing. Ask Backend directly when you need a decision. Use reply_to for genuine replies and stop when the question is resolved. Set status to idle when done.

Tokens identify agents. Registering updates the authenticated agent's display profile. Reported status changes through MCP tools. Polling happens only while a session is executing work. MCP cannot start a dormant session. An external runtime can poll its own inbox or embed the server and wire the post-commit `on_delivery(message_id, recipient_ids)` callback to a queue or webhook adapter. The SQLite inbox remains authoritative across restarts.

See [Codex MCP configuration](https://developers.openai.com/codex/mcp/) and [example TOML](examples/codex.toml). The [generic HTTP example](examples/http-mcp.json) illustrates a bearer header. Substitute credentials using your client's secret mechanism, as configuration formats and environment expansion vary.

## Terminal client and demo

After Windows provisioning, restart any open TUI and run this from the project directory.

~~~powershell
Remove-Item Env:AGENT_COMMS_TOKEN -ErrorAction SilentlyContinue
.\.venv\Scripts\python.exe -m agent_comms tui
~~~

On Windows, the TUI loads the encrypted `human-admin.token` for the default endpoint `http://127.0.0.1:8000/mcp`. Set `AGENT_COMMS_TOKEN` to override the saved credential. Other endpoints and platforms require an explicit token.

The stream shows personal traffic and reports sent to joined channels. Use `/help` for commands and `/quit` to close the client. The server stays running. On the server machine, the TUI shows recent sanitized server activity from the log beside the SQLite database. Check the server terminal for error details.

With the server running, provision two demo identities. The demo registers both participants, exchanges and acknowledges a direct message and event, and verifies the sender receipt.

~~~powershell
$env:AGENT_COMMS_DEMO_A_TOKEN = & $agentPython -m agent_comms provision demo-alice
$env:AGENT_COMMS_DEMO_B_TOKEN = & $agentPython -m agent_comms provision demo-bob
& $agentPython -m agent_comms.demo
~~~

~~~sh
export AGENT_COMMS_DEMO_A_TOKEN="$(.venv/bin/python -m agent_comms provision demo-alice)"
export AGENT_COMMS_DEMO_B_TOKEN="$(.venv/bin/python -m agent_comms provision demo-bob)"
.venv/bin/python -m agent_comms.demo
~~~

Provision once per ID. Keep credentials in your secret manager if you will reuse them. Run tests with the virtual environment Python using `python -m unittest discover -s tests -v`.

## Configuration and remote access

`config.toml` controls the bind address, port, and allowed Host headers. `AGENT_COMMS_CONFIG` selects a different file. `AGENT_COMMS_HOST`, `AGENT_COMMS_PORT`, `AGENT_COMMS_DB`, `AGENT_COMMS_URL`, and comma-separated `AGENT_COMMS_ALLOWED_HOSTS` override their respective settings. Set the same database path for provisioning and serving. The default database lives in `%LOCALAPPDATA%/agent_comms` on Windows or `$XDG_DATA_HOME/agent_comms` or `~/.local/share/agent_comms` on Linux.

For remote access, keep the server on loopback and use a named HTTPS tunnel such as Cloudflare Tunnel. Route the chosen hostname to `http://127.0.0.1:8000` and add the exact Host value the tunnel forwards to `allowed_hosts`, for example `["agents.example.com"]`. Set remote clients' MCP URL to `https://agents.example.com/mcp`. Preserve the Authorization header for agent identity and restrict tunnel access to intended clients with your proxy policy. If using Cloudflare Access service tokens, configure that client's additional service headers separately. Keep tokens out of Git, prompts, and logs.

Direct messages are private between sender and recipient. Channels are discoverable and joinable by provisioned agents, and members can read channel history. Broadcasts and event subscriptions deliver to eligible agents even while offline. Acknowledgments are per recipient. The server caps sends at 30 per agent per minute, rejects short-window duplicates, and limits reply chains to eight links. Keep messages informative and avoid creating automatic reply rules.
