"""Local web dashboard — watch the bot's game and result screen in a browser.

The bot joins Kahoot over a WebSocket as a player; that player "session" lives
inside this process and has no shareable URL you could open in a browser. So
instead this exposes what the bot sees as a small local web page: open
http://HOST:PORT to watch the join status, every question with the bot's pick,
and the final podium / result screen — all updating live.

One game runs at a time (the bot has a single active slot), so a module-level
`GAME` singleton holds the current state. `live.py` and `bot.py` update it; the
web page polls `/state` for JSON and re-renders.
"""

import time

from aiohttp import web


class GameState:
    """Snapshot of the current (or most recent) game, read by the web page."""

    def __init__(self) -> None:
        self.reset()

    def reset(self, pin: str = "", name: str = "") -> None:
        self.pin = pin
        self.name = name
        self.status = "idle"  # idle|checking|connecting|playing|over|error
        self.message = ""
        self.questions: list[dict] = []
        self.results: dict | None = None
        self._bump()

    def _bump(self) -> None:
        try:
            self.updated = time.time()
        except Exception:  # noqa: BLE001
            self.updated = 0

    # ── mutations (called from bot.py / live.py) ──────────────
    def start_game(self, pin: str, name: str = "") -> None:
        self.reset(pin, name)
        self.status = "checking"
        self._bump()

    def set_status(self, status: str, message: str = "") -> None:
        self.status = status
        if message:
            self.message = message
        self._bump()

    def set_joined(self, name: str) -> None:
        self.name = name
        self.status = "playing"
        self.message = ""
        self._bump()

    def add_question(self, record: dict) -> None:
        self.questions.append(record)
        self.status = "playing"
        self._bump()

    def set_public_answers(self, questions: list[dict]) -> None:
        """Public quizzes return every answer at once — show them as a list.

        Each question's `choices` are dicts with `answer` text and a `correct`
        flag (see kahoot/visibility.py)."""
        records = []
        for i, q in enumerate(questions):
            choices = q.get("choices", []) or []
            texts = [c.get("answer", "") for c in choices]
            picked = [j for j, c in enumerate(choices) if c.get("correct")]
            records.append({
                "n": i + 1,
                "text": q.get("question", ""),
                "choices": texts,
                "picked": picked,
                "answer_text": "",
                "type": "public",
                "submitted": False,
                "note": "" if texts else "Info slide — no answer.",
            })
        self.questions = records
        self.status = "over"
        self.message = "Public quiz — all answers shown."
        self._bump()

    def set_results(self, content: dict) -> None:
        self.results = content
        self.status = "over"
        self._bump()

    def as_dict(self) -> dict:
        return {
            "pin": self.pin,
            "name": self.name,
            "status": self.status,
            "message": self.message,
            "questions": self.questions,
            "results": self.results,
            "updated": self.updated,
        }


# Single shared instance imported by bot.py and kahoot/live.py.
GAME = GameState()


_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kahoot bot — live session</title>
<style>
  :root { color-scheme: dark; }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
         background: #1a1432; color: #fff; }
  header { padding: 16px 20px; background: #46178f; display: flex;
           align-items: center; gap: 14px; flex-wrap: wrap; }
  header h1 { font-size: 18px; margin: 0; }
  .pill { padding: 4px 12px; border-radius: 999px; font-size: 13px; font-weight: 700;
          background: rgba(255,255,255,.15); }
  .pill.live { background: #2bb673; }
  .pill.error { background: #e21b3c; }
  .pill.over { background: #1368ce; }
  main { padding: 20px; max-width: 760px; margin: 0 auto; }
  .msg { opacity: .85; margin: 8px 0 20px; }
  .q { background: #271c4d; border-radius: 14px; padding: 16px 18px; margin-bottom: 16px;
       box-shadow: 0 6px 18px rgba(0,0,0,.25); }
  .q h2 { font-size: 16px; margin: 0 0 12px; }
  .q .qn { color: #c9b8ff; font-weight: 800; margin-right: 6px; }
  .tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .tile { padding: 12px 14px; border-radius: 10px; font-weight: 700; font-size: 14px;
          display: flex; align-items: center; gap: 8px; opacity: .55; position: relative; }
  .tile.picked { opacity: 1; outline: 3px solid #fff; }
  .tile.picked::after { content: "✔"; position: absolute; right: 12px; font-size: 18px; }
  .c0 { background: #e21b3c; } .c1 { background: #1368ce; }
  .c2 { background: #d89e00; } .c3 { background: #26890c; }
  .c4 { background: #0aa3a3; } .c5 { background: #864cbf; }
  .answer { margin-top: 12px; font-size: 15px; }
  .answer b { color: #ffd34e; }
  .note { margin-top: 10px; color: #ffb3b3; font-size: 13px; }
  .text-answer { margin-top: 8px; padding: 12px 14px; border-radius: 10px;
                 background: #3a2a6b; font-size: 16px; }
  .results { text-align: center; background: #271c4d; border-radius: 18px;
             padding: 32px 20px; }
  .results h2 { font-size: 26px; margin: 0 0 18px; }
  .stat { display: inline-block; margin: 8px 14px; }
  .stat .v { font-size: 30px; font-weight: 800; display: block; }
  .stat .l { opacity: .7; font-size: 13px; }
  .empty { text-align: center; opacity: .6; margin-top: 60px; }
  footer { text-align: center; opacity: .4; font-size: 12px; padding: 16px; }
</style>
</head>
<body>
<header>
  <h1>🤖 Kahoot bot</h1>
  <span id="pin" class="pill">—</span>
  <span id="name" class="pill"></span>
  <span id="status" class="pill">connecting…</span>
</header>
<main>
  <div id="msg" class="msg"></div>
  <div id="content"></div>
</main>
<footer>Live view of the bot's session · auto-refreshing</footer>
<script>
const COLORS = 6;
function tile(i, text, picked) {
  const cls = "tile c" + (i % COLORS) + (picked ? " picked" : "");
  const letter = String.fromCharCode(65 + i);
  return `<div class="${cls}"><b>${letter}</b> ${escapeHtml(text)}</div>`;
}
function escapeHtml(s) {
  return String(s == null ? "" : s).replace(/[&<>"]/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}
function renderQuestion(q) {
  let body = `<h2><span class="qn">Q${q.n}</span>${escapeHtml(q.text || "(no text)")}</h2>`;
  if (q.choices && q.choices.length) {
    const picked = new Set(q.picked || []);
    body += `<div class="tiles">` +
      q.choices.map((c, i) => tile(i, c, picked.has(i))).join("") + `</div>`;
    if ((q.picked || []).length) {
      const letters = q.picked.map(i => String.fromCharCode(65 + i)).join(", ");
      body += `<div class="answer">🤖 Bot picked: <b>${letters}</b>` +
        (q.submitted ? " <span style='opacity:.7'>(auto-submitted)</span>" : "") + `</div>`;
    }
  } else if (q.answer_text) {
    body += `<div class="text-answer">🤖 <b>${escapeHtml(q.answer_text)}</b>` +
      (q.submitted ? " <span style='opacity:.6'>(auto-submitted)</span>" : "") + `</div>`;
  }
  if (q.note) body += `<div class="note">⚠️ ${escapeHtml(q.note)}</div>`;
  return `<div class="q">${body}</div>`;
}
function renderResults(r) {
  const stat = (v, l) => (v === null || v === undefined) ? "" :
    `<div class="stat"><span class="v">${escapeHtml(v)}</span><span class="l">${l}</span></div>`;
  return `<div class="results">
    <h2>🏁 ${escapeHtml(r.quizTitle || "Game over")}</h2>
    ${stat(r.rank, "Rank")}
    ${stat(r.totalScore, "Score")}
    ${stat(r.correctCount, "Correct")}
    ${stat(r.incorrectCount, "Wrong")}
  </div>`;
}
async function tick() {
  try {
    const s = await (await fetch("/state", { cache: "no-store" })).json();
    document.getElementById("pin").textContent = s.pin ? ("PIN " + s.pin) : "—";
    const nameEl = document.getElementById("name");
    nameEl.textContent = s.name || "";
    nameEl.style.display = s.name ? "" : "none";
    const st = document.getElementById("status");
    const labels = { idle: "idle", checking: "checking…", connecting: "connecting…",
                     playing: "● live", over: "game over", error: "error" };
    st.textContent = labels[s.status] || s.status;
    st.className = "pill" + (s.status === "playing" ? " live" :
                            s.status === "error" ? " error" :
                            s.status === "over" ? " over" : "");
    document.getElementById("msg").textContent = s.message || "";
    let html = "";
    if (s.results) html += renderResults(s.results);
    if (s.questions && s.questions.length) {
      html += [...s.questions].reverse().map(renderQuestion).join("");
    } else if (!s.results) {
      html = `<div class="empty">Waiting for the bot to join a game…<br>` +
             `Send a PIN to the bot on Telegram.</div>`;
    }
    document.getElementById("content").innerHTML = html;
  } catch (e) { /* keep polling */ }
}
tick();
setInterval(tick, 1000);
</script>
</body>
</html>"""


async def _index(_request: web.Request) -> web.Response:
    return web.Response(text=_PAGE, content_type="text/html")


async def _state(_request: web.Request) -> web.Response:
    return web.json_response(GAME.as_dict())


async def start_dashboard(host: str, port: int) -> str:
    """Start the dashboard web server on the running event loop.

    Returns the URL it's serving on. Never raises — a dashboard failure must not
    take down the bot.
    """
    app = web.Application()
    app.add_routes([web.get("/", _index), web.get("/state", _state)])
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    shown = "localhost" if host in ("0.0.0.0", "127.0.0.1") else host
    return f"http://{shown}:{port}"
