# Changelog

## [1.2.1] - 14:59 CET 22-12-2026

### Fixed

- `moodle_read` could run a function that changes something, without approval, when its `args` had thousands of fields. Parameter names that Moodle reserves are now refused.
- `moodle_download` overwrote a file named `<name>.part` in the folder you chose, and left a partial file after a lost connection.
- `moodle_upload` of a device such as `/dev/zero` never ended.
- The reply to `core_webservice_get_site_info` contained your private file access key. It is now left out.

## [1.2.0] - 19:37 CET 13-12-2026

### Added

- `moodle-mcp allow`: allow uploads and writes for a duration (`30m`, `2h`, `1d`), `until <time>`, `--calls N`, `--only PAT`, or `always`; revoke with `allow off`.
- `moodle-mcp approve`: type a duration (such as `30m`) or `always` at the prompt to allow the next calls too.
- `moodle-mcp --no-approval`: start the MCP server with approval disabled for that client.

## [1.1.0] - 00:06 CET 06-12-2026

### Changed

- `moodle_upload` and `moodle_write` run only after you approve them: `moodle-mcp approve` in a terminal shows the exact file or call, and the agent then repeats it. One approval runs one call, within 10 minutes.

## [1.0.3] - 12:43 CET 17-11-2026

### Added

- Published on PyPI as `moodle-mcp-server`: `uv tool install moodle-mcp-server` (or `pipx`) installs the `moodle-mcp` command, and `uvx moodle-mcp-server` runs the server without installing.

## [1.0.2] - 12:19 CET 16-11-2026

### Fixed

- `moodle_download`: notebooks (`.ipynb`) and other files Moodle serves as JSON are saved instead of being reported as a refusal; only Moodle's own error reply counts as one.

## [1.0.1] - 08:00 CET 16-11-2026

### Fixed

- `moodle_read` and `moodle_write`: an `args` field named `wsfunction` can no longer swap the checked function for another one.
- `moodle_download`: same-named files from different URLs no longer replace each other in the cache.

## [1.0.0] - 12:42 CEST 15-11-2026

### Added

- First release.
- `moodle_read`: runs read-only Moodle web-service functions (`_get_`, `_search_`, `_list_`).
- `moodle_write`: runs the functions that change things, such as submitting homework or posting; functions that handle keys, tokens or passwords, or call other functions, stay blocked.
- `moodle_upload` and `moodle_download`: move files to and from the site.
- `moodle-mcp login <site>`: signs in through the browser, which hands the key back to the terminal, or with a password on sites without single sign-on.
- `install`: registers the `moodlemobile://` link handler and, with `--mcp`, the server with Claude Code, Codex, Copilot CLI and Cursor.

[1.2.1]: https://github.com/MattFor/moodle-mcp/releases/tag/v1.2.1
[1.2.0]: https://github.com/MattFor/moodle-mcp/releases/tag/v1.2.0
[1.1.0]: https://github.com/MattFor/moodle-mcp/releases/tag/v1.1.0
[1.0.3]: https://github.com/MattFor/moodle-mcp/releases/tag/v1.0.3
[1.0.2]: https://github.com/MattFor/moodle-mcp/releases/tag/v1.0.2
[1.0.1]: https://github.com/MattFor/moodle-mcp/releases/tag/v1.0.1
[1.0.0]: https://github.com/MattFor/moodle-mcp/releases/tag/v1.0.0
