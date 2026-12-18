"""Print the CHANGELOG.md notes of one version, for the GitHub release.

Usage: release_notes.py --version v1.2.3 [--file CHANGELOG.md]

The changelog follows Keep a Changelog: each release is a
``## [1.2.3] - 2026-12-18`` heading followed by its notes, up to the next
``## `` heading or the link definitions at the end. Fails (exit code 1) when
the version has no entry or the entry is empty, so a release is never
published without notes.

Runs on the system Python of the CI runner: no dependencies.
"""
import re
import sys
from argparse import ArgumentParser

TAG_RE = re.compile(r'v?(\d+\.\d+\.\d+)')
HEADING_RE = re.compile(
    r'^## \[(?P<version>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?\s*$')
# "[1.0.0]: https://..." at the end of the file.
LINK_DEFINITION_RE = re.compile(r'^\[[^\]]+\]:\s')


class ChangelogError(Exception):
    pass


def parse_changelog(text: str) -> dict[str, str]:
    """Notes of every version in the changelog, ``[Unreleased]`` included."""
    sections: dict[str, list[str]] = {}
    current = None
    for line in text.replace('\r', '').split('\n'):
        heading = HEADING_RE.match(line)
        if heading:
            current = heading['version']
            if current in sections:
                raise ChangelogError(f'Version {current} is listed twice')
            if current != 'Unreleased' and not heading['date']:
                raise ChangelogError(
                    f'Version {current} has no date (## [{current}] - '
                    f'YYYY-MM-DD)')
            sections[current] = []
        elif line.startswith('## ') or LINK_DEFINITION_RE.match(line):
            current = None
        elif current is not None:
            sections[current].append(line)
    return {version: '\n'.join(lines).strip()
            for version, lines in sections.items()}


def release_notes(text: str, tag: str) -> str:
    match = TAG_RE.fullmatch(tag)
    if not match:
        raise ChangelogError(f'"{tag}" is not a version tag like v1.2.3')
    version = match[1]
    sections = parse_changelog(text)
    if version not in sections:
        raise ChangelogError(f'CHANGELOG has no entry for {version}')
    if not sections[version]:
        raise ChangelogError(f'The CHANGELOG entry for {version} is empty')
    return sections[version]


def main() -> int:
    parser = ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--version', required=True,
                        help='release tag, e.g. v1.2.3')
    parser.add_argument('--file', default='CHANGELOG.md',
                        help='changelog file')
    args = parser.parse_args()
    with open(args.file, encoding='utf-8') as file:
        text = file.read()
    try:
        print(release_notes(text, args.version))
    except ChangelogError as error:
        print(f'::error::{error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
