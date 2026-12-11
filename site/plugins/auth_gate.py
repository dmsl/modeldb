"""Password gate for the private demo (HTTP Basic auth, per-user logins).

Reads auth_users.json (next to the site, chmod 600): {"user": "pbkdf2_sha256$iters$salt_hex$hash_hex"}.
If the file is missing the site is NOT gated (so 127.0.0.1-only use keeps working); start.sh refuses
to bind to a non-loopback address without it.
"""
import base64, hashlib, hmac, json, os
from datasette import hookimpl

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "auth_users.json")


def _load():
    try:
        with open(PATH) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def _check(users, user, pw):
    rec = users.get(user)
    # always do one hash so unknown users cost the same time
    algo, iters, salt, want = (rec or "pbkdf2_sha256$200000$00$00").split("$")
    got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(iters)).hex()
    return rec is not None and hmac.compare_digest(got, want)


@hookimpl
def asgi_wrapper(datasette):
    def wrap(app):
        async def gated(scope, receive, send):
            users = _load()
            if scope["type"] != "http" or users is None:
                return await app(scope, receive, send)
            hdrs = dict(scope.get("headers") or [])
            # start.sh warms the home page once after a restart (first render takes ~4 s): only from the VM itself, only GET /
            client = (scope.get("client") or ("",))[0]
            if scope.get("path") == "/" and scope.get("method") == "GET" and hdrs.get(b"x-warm") == b"1" and client in ("127.0.0.1", "::1"):
                return await app(scope, receive, send)
            ok = False
            auth = hdrs.get(b"authorization", b"").decode("latin1")
            if auth.lower().startswith("basic "):
                try:
                    u, _, p = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
                    ok = _check(users, u, p)
                except Exception:
                    ok = False
            if ok:
                return await app(scope, receive, send)
            body = b"Login required (private demo, DMSL / University of Cyprus)."
            await send({"type": "http.response.start", "status": 401, "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"www-authenticate", b'Basic realm="LLM-MS catalogue (private demo)", charset="UTF-8"'),
                (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
        return gated
    return wrap
