"""Optional standalone station launcher: stdlib only, no .env, database driver or token."""

import argparse
import json
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit


def station_url(content: str, *, local_http: bool = False) -> str:
    try:
        config = json.loads(content)
        if not isinstance(config, dict) or set(config) != {"server_url"}:
            raise ValueError
        value = config["server_url"]
        if not isinstance(value, str) or len(value) > 500 or any(c.isspace() for c in value):
            raise ValueError
        url = urlsplit(value)
        if (
            url.scheme not in ({"https", "http"} if local_http else {"https"})
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
            or url.port == 0
            or "\\" in value
            or "*" in value
        ):
            raise ValueError
    except ValueError, TypeError, KeyError:
        raise ValueError(
            "Station configuration accepts only a trusted ERP server origin."
        ) from None
    return value.rstrip("/") + "/ui/station/"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--local-http", action="store_true", help="Local homologation only.")
    args = parser.parse_args()
    try:
        if args.config.stat().st_size > 2048:
            raise ValueError("Station configuration is too large.")
        url = station_url(args.config.read_text(encoding="utf8"), local_http=args.local_http)
    except OSError, ValueError:
        parser.exit(2, "Invalid station configuration. No server secrets are required.\n")
    if args.check:
        print(url)
    elif not webbrowser.open(url, new=2):
        parser.exit(1, "Open the configured ERP URL in your browser.\n")


if __name__ == "__main__":
    main()
