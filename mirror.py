#!/usr/bin/env python3
"""Publishes the CNE station list as a static snapshot.

Logs in to the CNE API, downloads the full station list and writes it under the output directory:

    v4/estaciones.json   the body of GET /api/v4/estaciones, byte for byte
    status.json          when it was fetched, and what was written

An answer that is not a station list writes nothing and exits with an error, so whatever publishes
the output directory keeps serving the last good snapshot.

Usage: CNE_EMAIL=... CNE_PASSWORD=... python3 mirror.py --out <directory>
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CNE_BASE_URL = "https://api.cne.cl"
SNAPSHOT_PATH = "v4/estaciones.json"
STATUS_PATH = "status.json"
TIMEOUT_SECONDS = 60


class MirrorError(Exception):
    """An answer the mirror does not publish."""


def send(request: urllib.request.Request, what: str) -> bytes:
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read()
            if response.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return body
    except urllib.error.HTTPError as error:
        raise MirrorError(f"{what} answered HTTP {error.code}") from error
    except (OSError, EOFError) as error:
        raise MirrorError(f"{what} failed: {error}") from error


def login(base_url: str, email: str, password: str) -> str:
    # RFC 3986 escaping: a "+" or an "&" in a credential must reach CNE as itself.
    form = urllib.parse.urlencode({"email": email, "password": password}, safe="", quote_via=urllib.parse.quote)
    request = urllib.request.Request(base_url + "/api/login", data=form.encode("ascii"), method="POST")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    body = send(request, "the login")
    try:
        token = json.loads(body)["token"]
    except (ValueError, KeyError, TypeError) as error:
        raise MirrorError("the login answered no token") from error
    if not isinstance(token, str) or not token:
        raise MirrorError("the login answered no token")
    return token


def fetch_stations(base_url: str, token: str) -> bytes:
    request = urllib.request.Request(base_url + "/api/v4/estaciones")
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Accept-Encoding", "gzip")
    return send(request, "the station list")


def count_stations(body: bytes) -> int:
    """The number of stations in a body worth publishing; anything else raises."""
    try:
        stations = json.loads(body)
    except ValueError as error:
        raise MirrorError("the station list is not JSON") from error
    # CNE answers a rejected token with a 200 and a {"status": ...} object.
    if not isinstance(stations, list):
        raise MirrorError("the station list is not an array")
    if not stations:
        raise MirrorError("the station list is empty")
    if not all(isinstance(station, dict) for station in stations):
        raise MirrorError("the station list holds an element that is not an object")
    return len(stations)


def publish(out: Path, body: bytes, stations: int, fetched_at: datetime) -> None:
    snapshot = out / SNAPSHOT_PATH
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    snapshot.write_bytes(body)
    status = {
        "fetched_at": fetched_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "stations": stations,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    (out / STATUS_PATH).write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")


def run(base_url: str, email: str, password: str, out: Path, now: datetime | None = None) -> int:
    """Fetches and publishes one snapshot; returns its station count."""
    token = login(base_url, email, password)
    body = fetch_stations(base_url, token)
    stations = count_stations(body)
    publish(out, body, stations, now or datetime.now(timezone.utc))
    return stations


def main(argv: list[str] | None = None, environment: dict[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish the CNE station list as a static snapshot.")
    parser.add_argument("--out", required=True, type=Path, help="directory the snapshot is written under")
    parser.add_argument("--base-url", default=CNE_BASE_URL, help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    environment = os.environ if environment is None else environment

    credentials = {name: environment.get(name, "") for name in ("CNE_EMAIL", "CNE_PASSWORD")}
    missing = [name for name, value in credentials.items() if not value]
    if missing:
        print(f"mirror: {' and '.join(missing)} not set", file=sys.stderr)
        return 1

    try:
        stations = run(arguments.base_url, credentials["CNE_EMAIL"], credentials["CNE_PASSWORD"], arguments.out)
    except MirrorError as error:
        print(f"mirror: nothing published: {error}", file=sys.stderr)
        return 1
    print(f"mirror: published {stations} stations")
    return 0


if __name__ == "__main__":
    sys.exit(main())
