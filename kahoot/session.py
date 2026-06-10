"""Reserve a Kahoot session and decode the session token.

Kahoot returns a base64 `x-kahoot-session-token` header and a JavaScript
`challenge` in the body. Evaluating the challenge yields a "mask" string; the
real token is the base64-decoded header XOR'd with that mask (mask repeats):

    token[i] = raw[i] XOR mask[i % len(mask)]

We evaluate the challenge with Node.js (reliable across Python versions, unlike
js2py which breaks on 3.12+). Decoding never raises — on failure it returns an
empty token, so the public-quiz path (which only needs the quiz uuid) still
works.
"""

import base64
import os
import subprocess
import time

import aiohttp

from errors import GameNotFoundError

# Indirect eval runs the challenge in global scope and returns its completion
# value (the mask string). The challenge is passed via env var to avoid any
# command-line quoting issues.
# The Kahoot challenge calls `this.angular.isString(...)` (only to guard a
# console.log) and does the real work with lodash's `_.replace(str, /re/, fn)`.
# We stub `angular` as a proxy whose every method is a no-op returning false,
# and provide a minimal `_` with a `replace` shim. The challenge is run via
# indirect eval in global scope; its completion value is the mask string.
_NODE_SCRIPT = (
    "var window=globalThis;var self=globalThis;"
    "var navigator={userAgent:'Mozilla/5.0'};var document={};var location={};"
    "globalThis.angular=new Proxy({},{get:function(){return function(){return false;};}});"
    "globalThis._={"
    "replace:function(s,p,r){return String(s).replace(p,r);},"
    "join:function(a,sep){return a.join(sep);},"
    "split:function(s,sep){return String(s).split(sep);},"
    "map:function(a,f){return Array.prototype.map.call(a,f);}"
    "};"
    "const c=process.env.KAHOOT_CHALLENGE;"
    "try{let r=(0,eval)(c);process.stdout.write(String(r));}"
    "catch(e){console.error(e&&e.stack?e.stack:String(e));process.exit(2);}"
)


def _solve_challenge(challenge: str) -> str | None:
    if not challenge:
        return None
    try:
        env = dict(os.environ, KAHOOT_CHALLENGE=challenge)
        proc = subprocess.run(
            ["node", "-e", _NODE_SCRIPT],
            capture_output=True,
            text=True,
            timeout=10,
            env=env,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
        print(f"[Challenge solve] node exited {proc.returncode}: {proc.stderr.strip()[:300]}")
        print(f"[Challenge raw] {challenge[:600]!r}")
    except FileNotFoundError:
        print("[Challenge solve] Node.js not found — private-quiz token decode unavailable.")
    except Exception as e:  # noqa: BLE001
        print(f"[Challenge solve error] {e}")
    return None


def decode_session_token(encoded: str, challenge: str) -> str:
    """Return the decoded session token, or "" if it can't be decoded."""
    try:
        raw = base64.b64decode(encoded)
    except Exception:  # noqa: BLE001
        return ""

    mask = _solve_challenge(challenge)
    if not mask:
        return ""

    try:
        return "".join(chr(raw[i] ^ ord(mask[i % len(mask)])) for i in range(len(raw)))
    except Exception:  # noqa: BLE001
        return ""


async def get_session(session: aiohttp.ClientSession, pin: str) -> tuple[str, str]:
    """Return (token, quiz_uuid). Raises GameNotFoundError if the PIN is invalid."""
    ts = int(time.time() * 1000)
    url = f"https://kahoot.it/reserve/session/{pin}/?{ts}"

    async with session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as r:
        if r.status != 200:
            raise GameNotFoundError(f"No game found for PIN {pin} (HTTP {r.status})")
        encoded_token = r.headers.get("x-kahoot-session-token", "")
        body = await r.json(content_type=None)

    challenge = body.get("challenge", "")
    quiz_uuid = body.get("kahootId", "")
    token = decode_session_token(encoded_token, challenge) if encoded_token else ""
    return token, quiz_uuid
