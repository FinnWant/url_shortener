"""Create, list and delete short links through the shortener's HTTP API.

Usage:
    python -m cli [--url URL] [--token TOKEN] create TARGET [--code CODE]
    python -m cli [--url URL] [--token TOKEN] list [--json]
    python -m cli [--url URL] [--token TOKEN] delete CODE

The server URL and admin token default to $SHORTENER_URL and $SHORTENER_TOKEN.
Standard library only, so it runs without installing the server's dependencies.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8000"


class ApiError(Exception):
    pass


class Client:
    def __init__(self, base_url: str, token: str, timeout: float = 10):
        self.base = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def request(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            detail = e.reason
            try:
                d = json.loads(e.read()).get("detail", detail)
                detail = d if isinstance(d, str) else "; ".join(
                    x.get("msg", str(x)) if isinstance(x, dict) else str(x) for x in d)
            except (ValueError, AttributeError, TypeError):
                pass
            if e.code == 401:
                detail = "invalid or missing token (set SHORTENER_TOKEN or pass --token)"
            raise ApiError(f"{e.code}: {detail}") from None
        except urllib.error.URLError as e:
            raise ApiError(f"cannot reach {self.base}: {e.reason}") from None
        except (TimeoutError, OSError) as e:
            raise ApiError(f"cannot reach {self.base}: {e}") from None

    def create(self, target: str, code: str | None = None) -> dict:
        body = {"target": target}
        if code is not None:
            body["code"] = code
        return self.request("POST", "/api/links", body)

    def list(self) -> list[dict]:
        return self.request("GET", "/api/links")

    def delete(self, code: str) -> None:
        self.request("DELETE", "/api/links/" + urllib.parse.quote(code, safe=""))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m cli", description="Manage short links.")
    p.add_argument("--url", default=os.environ.get("SHORTENER_URL", DEFAULT_URL),
                   help="server base URL (default: $SHORTENER_URL or %(default)s)")
    p.add_argument("--token", default=os.environ.get("SHORTENER_TOKEN"),
                   help="admin token (default: $SHORTENER_TOKEN)")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("create", help="create a short link")
    c.add_argument("target", help="http(s) URL to redirect to")
    c.add_argument("--code", help="custom short code (random if omitted)")
    ls = sub.add_parser("list", help="list links with click counts")
    ls.add_argument("--json", action="store_true", help="print raw JSON")
    d = sub.add_parser("delete", help="delete a link and its clicks")
    d.add_argument("code")
    return p


def main(argv: list[str] | None = None, out=None, err=None) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    args = build_parser().parse_args(argv)
    if not args.token:
        print("error: no admin token; set SHORTENER_TOKEN or pass --token", file=err)
        return 2
    client = Client(args.url, args.token)
    try:
        if args.command == "create":
            link = client.create(args.target, args.code)
            print(f"{client.base}/{link['code']} -> {link['target']}", file=out)
        elif args.command == "list":
            links = client.list()
            if args.json:
                print(json.dumps(links, indent=2), file=out)
            elif not links:
                print("no links", file=out)
            else:
                w = max(4, *(len(l["code"]) for l in links))
                print(f"{'CODE':<{w}}  {'CLICKS':>6}  TARGET", file=out)
                for l in links:
                    print(f"{l['code']:<{w}}  {l['clicks']:>6}  {l['target']}", file=out)
        elif args.command == "delete":
            client.delete(args.code)
            print(f"deleted {args.code}", file=out)
    except ApiError as e:
        print(f"error: {e}", file=err)
        return 1
    return 0
