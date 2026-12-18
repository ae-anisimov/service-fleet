"""Read and merge YAML configuration files."""

import os

import yaml

from app.config.types import ConfigError
from app.utils.system import find_files, merge_dicts


def load_yaml_config(config_dir: str) -> dict:
    if not os.path.isdir(config_dir):
        raise ConfigError('Configuration directory does not exist')

    config = {}
    # Sorted: files are merged in a stable order, a later file overriding
    # the same keys of an earlier one.
    paths = sorted(path for _, path in find_files(config_dir)
                   if path.endswith(('.yaml', '.yml')))
    for path in paths:
        with open(path) as config_file:
            try:
                merge_dicts(config, yaml.safe_load(config_file) or {})
            except yaml.YAMLError as error:
                raise ConfigError(
                    f'Error while reading file {path}: {error}') from error
    return config
