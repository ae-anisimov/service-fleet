# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- Architecture overview (`docs/architecture.md`): components, the Socket.IO
  protocol, from configuration to scripts, pod self-update, design decisions
- Code conventions in `docs/development.md` and `AGENTS.md` for coding
  agents

### Changed

- CI also runs the tests for pull requests into `develop`

## [1.0.0] - 2026-12-18

First public release.

### Added

- Web dashboard (Flask master) with live pod and service-instance statuses
  over Socket.IO
- Pod agent for Linux and macOS: runs instance commands through bash,
  monitors instances in the background
- HTTP or command-based health checks and busy checks
- Start, stop and update actions with streamed action logs
- Repository-based and custom update workflows, pod self-update
- YAML configuration with templates
- User accounts, roles and an activity log
- Errors page with an unread counter for errors from the master, pods and
  updaters
- Light, dark and auto themes
- Development stand on Docker Compose

[Unreleased]: https://github.com/ae-anisimov/service-fleet/compare/v1.0.0...HEAD
[1.0.0]: https://github.com/ae-anisimov/service-fleet/releases/tag/v1.0.0
