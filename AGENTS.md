# Instructions for coding agents

Service Fleet is a self-hosted dashboard that monitors and operates
services on Linux and macOS hosts: a Flask master and pod agents that run
bash scripts. See [README.md](README.md).

## Read first

- [docs/architecture.md](docs/architecture.md): components, the Socket.IO
  protocol, how the configuration becomes scripts, design decisions.
- [docs/development.md](docs/development.md): tests, code conventions and
  what not to do.
- The reference documents in [docs/](docs/README.md) describe the current
  behavior; read the one a change touches.

These documents are the only description of the project. Do not keep a
second one (specs, notes, plans) in the repository: when something changes,
change them.

## How to work

- A non-trivial change (the protocol, what a pod runs, the configuration
  format, permissions, the database, or several of master, pod and UI)
  starts with a short plan: the behavior, how it fails, what is left out,
  which tests prove it. Write code once the plan is agreed.
- Every change of behavior comes with tests and with the README and `docs/`
  updated in the same change.
- Run the main suite (`.venv/bin/python -m pytest`) and, for UI changes, the
  UI tests (`.venv/bin/python -m pytest tests/ui`).
- Work on `develop` or a `feature/*` branch, never on `main`.
