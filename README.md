# Moodle MCP

[![CI](https://github.com/MattFor/moodle-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/MattFor/moodle-mcp/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/moodle-mcp-server)](https://pypi.org/project/moodle-mcp-server/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![MCP Registry](https://img.shields.io/badge/MCP%20Registry-moodle--mcp-blue)](https://registry.modelcontextprotocol.io/?q=io.github.MattFor/moodle-mcp)
![|](https://img.shields.io/badge/-6e7681?style=flat)
[![Discord](https://img.shields.io/badge/Discord-5865F2?logo=discord&logoColor=white)](https://discord.gg/T2yNra8A9x)
[![Ko-fi](https://img.shields.io/badge/Ko--fi-FF5E5B?logo=kofi&logoColor=white)](https://ko-fi.com/mattfor)

MCP server that lets AI agents use a Moodle account: courses, deadlines, grades, files and homework submissions.

Website: [moodle.mattfor.com](https://moodle.mattfor.com), for students and teachers.

![Moodle MCP on a made-up site: the sign-in and the allowances, two deadlines and two grades with feedback as an agent reads them, and moodle-mcp approve asking before a report is handed in](https://raw.githubusercontent.com/MattFor/moodle-mcp/master/docs/images/showcase.png)

<!-- mcp-name: io.github.MattFor/moodle-mcp -->

## Requirements

- Linux, Python 3.10+, `~/.local/bin` on `PATH`
- A [Moodle](https://moodle.org) site that allows the Moodle app
- Any MCP client: Claude Code, Codex, Copilot CLI, Cursor, …

## Install

```sh
git clone https://github.com/MattFor/moodle-mcp
cd moodle-mcp
./install --all
moodle-mcp login moodle.example.edu
```

`--all` registers the server with the clients above that it finds. For any other client, add a stdio server with the command `moodle-mcp`. `login` signs in through your browser, or asks for your password if the site signs in that way.

Or from PyPI, then register it with your client yourself:

```sh
uv tool install moodle-mcp-server   # or: pipx install moodle-mcp-server
claude mcp add --scope user moodle -- moodle-mcp
moodle-mcp login moodle.example.edu
```

Installed this way, the browser cannot hand the sign-in back by itself: copy the "launch the app" link from the sign-in page and paste it into `login`.

## Usage

Ask your agent what is due this week, or to hand in `report.pdf` for an assignment. Reading runs freely.

By default, every upload and change waits for you. Run `moodle-mcp approve` in a terminal, check the action it shows, and type `yes` (once), a duration like `30m`, or `always`.

You can also manage allowances directly:

```sh
moodle-mcp allow 30m                                # allow for 30 minutes (s, m, h, d, w)
moodle-mcp allow until 22:00                        # allow until a local time or date
moodle-mcp allow --calls 3 --only 'moodle_upload,mod_assign_*'
moodle-mcp allow always                             # never ask until turned off
moodle-mcp allow off                                # require approval again
```

To disable approval for one MCP client, pass `--no-approval` when registering the server (`moodle-mcp --no-approval`). Functions that handle keys, tokens or passwords, or call other functions, stay blocked either way. When the site expires the key, run `login` again.

## Removal

```sh
claude mcp remove --scope user moodle; codex mcp remove moodle; copilot mcp remove moodle
rm -r ~/.local/bin/moodle-mcp ~/.local/share/applications/moodle-mcp.desktop ~/.config/moodle-mcp ~/.cache/moodle-mcp ~/.local/state/moodle-mcp
```

Remove `moodle` from `~/.cursor/mcp.json` if you use Cursor. Installed from PyPI, run `uv tool uninstall moodle-mcp-server` (or `pipx uninstall moodle-mcp-server`) instead of removing `~/.local/bin/moodle-mcp`.

## License

MIT, see [LICENSE](LICENSE). By [MattFor](https://github.com/MattFor).
