# Configuration

The master reads every `*.yaml` and `*.yml` file in `MASTER_CONFIG_DIR`
(defaults to `config/`), including subdirectories, and merges them into one configuration
in path order: dictionaries are merged, and a later file replaces the scalar
and list values of an earlier one. The development stand selects
`dev/config/`.

```yaml
env: {}                       # Environment variables shared by all pods

pods:                         # Pod definitions
  pod-name:                   # Name of a pod
    extends: "" | []          # Config path(s) to inherit, including nested extends/from references
    os: ""                    # Icon in the dashboard: linux, mac, or win (no Windows agent)
    env: {}                   # Pod-specific environment variables
    logs: "" | []             # Pod log file path(s); nested lists are supported

    repo:                     # Repository used by the pod (self-update needs repo, start and stop)
      path: ""                # Repository path: the checkout the pod agent runs from
      before:                 # Actions to run before updating the repository
        working_path: ""      # Working directory for the command
        cmd: "" | []          # Command or list of commands
      after:                  # Actions to run after updating the repository
        working_path: ""      # Working directory for the command
        cmd: "" | []          # Command or list of commands

    start:                    # Command to start the pod service
      working_path: ""
      cmd: "" | []

    stop:                     # Command to stop the pod service
      working_path: ""
      cmd: "" | []

    ssh:                      # SSH connection settings
      host: ""
      username: ""

services:                     # Service definitions
  service-name:               # Name of a service
    extends: "" | []          # Config path(s) to inherit
    description: ""           # Human-readable service description
    repo_url: ""              # Git repository URL
    changelog_url: ""         # Changelog URL

    instances:                # Service instances
      instance-name:          # Name of an instance
        pod: ""               # Pod where this instance runs
        description: ""       # Overrides the service description
        repo_url: ""          # Overrides the service repository URL
        changelog_url: ""     # Overrides the service changelog URL
        ports: int | []       # Port number or list of ports
        url: ""               # Instance URL shown in the dashboard
        env: {}               # Instance-specific environment variables
        logs: "" | []         # Instance log file path(s); nested lists are supported
        update_only: false    # If true, only the update action is allowed

        repo:                 # Repository update configuration
          path: ""            # Repository path
          before:             # Actions to run before updating the repository
            working_path: ""  # Working directory for the command
            cmd: "" | []      # Command or list of commands
          after:              # Actions to run after updating the repository
            working_path: ""  # Working directory for the command
            cmd: "" | []      # Command or list of commands

        custom:               # Custom deployment configuration
          update:             # Custom update command
            working_path: ""  # Working directory for the command
            cmd: "" | []      # Command or list of commands
          version:            # Command used to read the current version
            working_path: ""  # Working directory for the command
            cmd: "" | []      # Command or list of commands
            regex: ""         # Regex with a capture group for the version

        start:                # Command to start this instance
          working_path: ""    # Working directory for the command
          cmd: "" | []        # Command or list of commands

        stop:                 # Command to stop this instance
          working_path: ""    # Working directory for the command
          cmd: "" | []        # Command or list of commands

        healthcheck:          # Instance health-check settings
          url: ""             # URL to request for an HTTP health check
          working_path: ""    # Working directory for a command health check
          cmd: "" | []        # Command or list of commands for a health check
          expected_result:    # Accepted response
            codes: [0, 200]   # Accepted HTTP status codes or command exit codes
            regex: ""         # Regex that must match the response body or command output

        busycheck:            # Settings checked before stop/update actions
          url: ""             # URL to request for an HTTP busy check
          working_path: ""    # Working directory for a command busy check
          cmd: "" | []        # Command or list of commands for a busy check
          expected_result:    # Result that means the instance is busy
            codes: [0, 200]   # Accepted HTTP status codes or command exit codes
            regex: ""         # Regex that must match the response body or command output

# Generic value reference. Use this mapping in place of any configuration value.
any-field-from:
  from: ""                   # Config path whose value should be reused
  find: ""                   # Text to find in a referenced string
  replace: ""                # Replacement text
  is_regex: false            # Treat find as a regular expression

# Read a value from the master process environment.
any-field-from-env:
  from_env: ""               # Environment variable name
```

Configuration supports reusable YAML fragments via `extends`, references to
other values via `from`, environment-variable references via `from_env`, and
string replacement with `find` and `replace`. Service instances can define
ports, URLs, environment variables, log paths, health checks, busy checks,
start/stop commands, and repository or custom update commands. See
[`dev/config/`](../dev/config/) for a working example.

## Repository updates

An update of a pod or an instance with `repo` runs these steps on the pod,
with the revision typed in the dashboard (a branch, a tag or a commit hash)
in `$REVISION`:

1. `git fetch --prune origin` in `repo/path`, then a check that the revision
   exists. A typo or an unreachable remote fails the update here, before the
   service is stopped.
2. The `stop` command.
3. `repo/before`, the checkout, `repo/after`. A branch is checked out
   tracking `origin/<branch>` and fast-forwarded to it; a local branch that
   has diverged from `origin` fails the update instead of losing commits. A
   tag or a commit is checked out detached.
4. The `start` command (for an instance, unless the update was started
   without restart).

The working copy must be a git clone whose remote is named `origin`, and
the pod's user must be able to fetch from it without a prompt (an SSH key or
stored credentials). A pod updates itself through `updater.py` from the
checkout the agent runs from, so the pod's `repo/path` is normally that
checkout.

Top-level keys other than `env`, `pods` and `services` are free: use them for
templates (`extends: templates/linux`). References are paths separated by `/`;
list items are addressed by index (`pods/pod-a/logs/0`).

## `extends` with several bases

The item's own values always win. Among the bases of an `extends` list, the
**earlier** base wins: with `extends: [templates/a, templates/b]`, a key set
by both templates gets the value from `templates/a`. Since this is easy to
get the wrong way round, the master logs a warning for every such key when
it loads the configuration at start:

```text
WARNING  Config "pods/pod-a": "os" is set by both "templates/linux" and "templates/mac" in extends; the earlier "templates/linux" wins
```

Nested dictionaries are compared key by key (`start/cmd`). Equal values and
keys the item sets itself are not reported. To silence the warning, set the
key in the item itself or remove it from one of the templates.

## Unknown keys

A pod, service or instance key that is not listed above is an error, so a
typo such as `helthcheck` stops the master from loading the configuration
instead of silently dropping the setting:

```text
Unknown key "helthcheck" in "services/web/instances/main", did you mean "healthcheck"?
```

Keys brought in by `extends` are checked too, and the error names the item
that uses the template. Keys inside commands and checks (`cmd`, `url`,
`expected_result` and so on) are not checked.

> **Configuration trust:** pod agents execute configured commands through the
> shell. Only use YAML files that you trust and have reviewed.

Environment variables of the processes are listed in [environment.md](environment.md).
