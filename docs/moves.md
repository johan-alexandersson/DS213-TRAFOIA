# Moves log

Every file or folder that moved or was renamed in this repo, newest first. It is for anything outside
this repo that names one of its paths: other repos, servers, synced folders, memory files and other
LLM sessions. To fix your side: find the old path in the table, replace it with the new one, and
check the "What else changes" column.

Rules (`CLAUDE.md`, Repo layout): a move gets its rows here in the same commit, with every mention
inside this repo already updated. Old paths in `docs/archive/` stay as written: that is history.

## Public preparation: legacy recovery payload externalised

| Old path | New path | What else changes |
|---|---|---|
| `recovery/factory_ds213/DS213_ECHO_v20.11.26.hex` (tracked binary) | Same local path, downloaded directly from pinned upstream | Follow `recovery/factory_ds213/README.md` before factory restore; file is ignored by git. Original remains in the private historical backup. The project's `release/DS213_scope.hex` is unchanged. |
