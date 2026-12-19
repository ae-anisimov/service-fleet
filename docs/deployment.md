# Running the processes

This is a launch template for your own setup; for a local playground use the
[development stand](../dev/README.md).

Install the Python dependencies in a virtual environment:

```sh
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

See [Supported platforms](../README.md#supported-platforms) for the
requirements. The master and each pod agent run as separate processes. The
master requires `DASHBOARD_TOKEN` and `MASTER_CACHE_PATH`; a pod requires
the same token plus its master URL, pod name, and cache path. The pod name
must match a pod key in the selected YAML configuration. Prepare a
configuration for your environment before starting these processes; the
commands below are a launch template, not a complete service deployment.

Start the master:

```sh
mkdir -p "$PWD/.local/master"
export DASHBOARD_TOKEN='replace-with-a-long-random-token'
export MASTER_CACHE_PATH="$PWD/.local/master"
export MASTER_CONFIG_DIR='/path/to/your/config'
python master.py --host 127.0.0.1 --port 7770
```

In another terminal, activate the same virtual environment and start an agent
whose name matches a pod in that configuration:

```sh
mkdir -p "$PWD/.local/pod"
export DASHBOARD_TOKEN='replace-with-a-long-random-token'
export DASHBOARD_URL='http://master-host:7770'
export POD_NAME='your-pod-key'
export POD_CACHE_PATH="$PWD/.local/pod"
python pod.py
```

The master accepts `--host` and `--port` arguments. Bind to a reachable address
when agents run on another machine, and set `DASHBOARD_URL` to that address.
The development stand also includes a mock service and matching configuration;
use Docker Compose to run that complete local setup.

All variables are listed in [environment.md](environment.md), the YAML
format in [configuration.md](configuration.md).

## Pod self-update

Pod self-update uses `updater.py` and requires a configured repository plus
working pod start/stop commands (`repo`, `start` and `stop` of the pod in
[configuration.md](configuration.md)). The agent stops itself and starts
`updater.py` from its own checkout with the Python it runs on; the updater
streams the log of the update (see
[repository updates](configuration.md#repository-updates)) and the `start`
command brings the new agent up. `start` must therefore start the agent in
the background (for example through systemd or launchd). Without all three
the dashboard disables the pod's **Update** button and its tooltip says
what is missing. How the master hands over from the updater to the new
agent is in [architecture.md](architecture.md#pod-self-update).
The development stand does not configure or run pod self-update, so the
button is disabled there.
