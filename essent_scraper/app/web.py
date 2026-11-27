"""Small ingress UI: status, run buttons, discovered values, logs."""

from __future__ import annotations

import io
import json
import logging
import zipfile
from pathlib import Path

import yaml
from aiohttp import web

from . import extract as extract_mod
from . import ha
from . import preview as preview_mod
from .logbuf import BUFFER
from .runner import Runner
from .settings import Settings

log = logging.getLogger("essent.web")

PAGE = """<!doctype html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Essent Tarieven</title>
<style>
  :root {
    color-scheme: light dark;
    --bg: #f5f6f8; --card: #fff; --text: #1b1d21; --muted: #6b7280;
    --line: #e5e7eb; --accent: #0b6bcb; --ok: #12805c; --warn: #b45309; --err: #b91c1c;
  }
  @media (prefers-color-scheme: dark) {
    :root { --bg:#111318; --card:#1a1d23; --text:#e8eaed; --muted:#9aa0aa;
            --line:#2a2f38; --accent:#5aa2ff; --ok:#3ddc97; --warn:#fbbf24; --err:#f87171; }
  }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--text);
         font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif; }
  header { padding:18px 20px 8px; }
  h1 { font-size:20px; margin:0 0 2px; }
  .sub { color:var(--muted); font-size:13px; }
  main { padding:12px 20px 40px; display:grid; gap:16px; max-width:1100px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px; }
  .row { display:flex; flex-wrap:wrap; gap:10px; align-items:center; }
  .badge { display:inline-block; padding:2px 9px; border-radius:999px; font-size:12px;
           font-weight:600; border:1px solid var(--line); }
  .badge.idle { color:var(--ok); } .badge.running { color:var(--accent); }
  .badge.error { color:var(--err); }
  button { font:inherit; border-radius:9px; border:1px solid var(--line);
           background:var(--card); color:var(--text); padding:8px 14px; cursor:pointer; }
  button.primary { background:var(--accent); border-color:var(--accent); color:#fff; }
  button:disabled { opacity:.5; cursor:not-allowed; }
  select { font:inherit; border-radius:9px; border:1px solid var(--line);
           background:var(--card); color:var(--text); padding:7px 10px; }
  table { width:100%; border-collapse:collapse; font-size:14px; }
  th,td { text-align:left; padding:7px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { color:var(--muted); font-weight:600; font-size:12px; text-transform:uppercase; letter-spacing:.03em; }
  code { background:rgba(127,127,127,.12); padding:1px 5px; border-radius:5px; font-size:12.5px; }
  textarea { width:100%; min-height:170px; font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;
             background:var(--bg); color:var(--text); border:1px solid var(--line); border-radius:9px; padding:10px; }
  pre { margin:0; max-height:320px; overflow:auto; font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;
        white-space:pre-wrap; color:var(--muted); }
  .muted { color:var(--muted); }
  .err { color:var(--err); } .ok { color:var(--ok); } .warn { color:var(--warn); }
  .grid2 { display:grid; gap:16px; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); }
  details summary { cursor:pointer; color:var(--muted); }
  a { color:var(--accent); }
</style>
</head>
<body>
<header>
  <h1>Essent Tarieven</h1>
  <div class="sub">Leest je contracttarieven uit Mijn Essent en schrijft ze naar input_number helpers.</div>
</header>
<main>
  <section class="card">
    <div class="row" style="justify-content:space-between">
      <div class="row">
        <span id="state" class="badge idle">idle</span>
        <span id="message" class="muted"></span>
      </div>
      <div class="row">
        <button id="run" class="primary">Nu bijwerken</button>
        <button id="discover">Ontdekken</button>
        <button id="download">Capture downloaden</button>
      </div>
    </div>
    <div class="grid2" style="margin-top:14px">
      <div>
        <div class="muted">Laatste run</div>
        <div id="last"></div>
        <div class="muted" style="margin-top:8px">Volgende run</div>
        <div id="next"></div>
      </div>
      <div>
        <div class="muted">Sessie</div>
        <div id="session"></div>
        <div class="muted" style="margin-top:8px">Mapping-bestand</div>
        <div><code id="mapping-file"></code></div>
      </div>
    </div>
  </section>

  <section class="card">
    <div class="row" style="justify-content:space-between; margin-bottom:10px">
      <strong>Gevonden tarieven</strong>
      <span class="muted" id="counts"></span>
    </div>
    <div style="overflow:auto">
      <table>
        <thead><tr><th>Sleutel</th><th>Waarde</th><th>Eenheid</th><th>Btw</th><th>Zekerheid</th><th>Entity</th></tr></thead>
        <tbody id="values"><tr><td colspan="6" class="muted">Nog geen run uitgevoerd.</td></tr></tbody>
      </table>
    </div>
    <details style="margin-top:12px"><summary>Context van de laatst gevonden waarden</summary>
      <pre id="contexts"></pre>
    </details>
  </section>

  <section class="card">
    <div class="row" style="justify-content:space-between; margin-bottom:10px">
      <strong>Resultaat laatste push</strong>
      <span class="muted">input_number.set_value</span>
    </div>
    <pre id="push">—</pre>
  </section>

  <section class="card">
    <div class="row" style="justify-content:space-between; margin-bottom:10px">
      <strong>Testen zonder Home Assistant</strong>
      <div class="row">
        <select id="vat">
          <option value="auto">btw: auto</option>
          <option value="excl">btw: excl</option>
          <option value="incl">btw: incl</option>
        </select>
        <button id="preview-run" class="primary">Preview</button>
      </div>
    </div>
    <div class="muted" style="margin-bottom:8px">
      Plak de zichtbare tekst van de tarievenpagina (Ctrl+A, Ctrl+C). Er wordt niets
      opgeslagen, niets ingelogd en niets naar Home Assistant geschreven.
    </div>
    <textarea id="preview-input" spellcheck="false" placeholder="Tarieven stroom&#10;Totaal elektriciteit Normaaltarief (1 t/m 2.900 kWh)&#10;€ 0,28000/kWh"></textarea>
    <pre id="preview-out" style="margin-top:10px">—</pre>
  </section>

  <section class="card">
    <div class="row" style="justify-content:space-between; margin-bottom:10px">
      <strong>Mapping</strong>
      <button id="save">Opslaan</button>
    </div>
    <div class="muted" style="margin-bottom:8px">Sleutel → input_number entity. Zie de README voor het mapping-bestand.</div>
    <textarea id="mapping" spellcheck="false"></textarea>
    <div id="saved" class="muted" style="margin-top:6px"></div>
  </section>

  <section class="card">
    <div class="row" style="justify-content:space-between; margin-bottom:10px">
      <strong>Log</strong>
      <span class="muted">laatste 600 regels</span>
    </div>
    <pre id="log">—</pre>
  </section>
</main>
<script>
const BASE = location.pathname.endsWith('/') ? location.pathname : location.pathname + '/';
const $ = (id) => document.getElementById(id);
let busy = false;

function badge(state) {
  const el = $('state');
  el.textContent = state;
  el.className = 'badge ' + (state === 'running' ? 'running' : state === 'error' ? 'error' : 'idle');
}

function fmt(value) {
  if (value === null || value === undefined) return '—';
  return Number(value).toLocaleString('nl-NL', {maximumFractionDigits: 6});
}

async function refresh() {
  try {
    const r = await fetch(BASE + 'api/status', {cache: 'no-store'});
    const s = await r.json();
    badge(s.state);
    $('message').textContent = s.message || '';
    $('message').className = s.state === 'error' ? 'err' : 'muted';
    $('next').textContent = s.next_run || '—';
    $('mapping-file').textContent = s.mapping_file || '';
    $('session').innerHTML =
      '<span class="' + (s.session.storage_state ? 'ok' : 'warn') + '">sessie ' +
      (s.session.storage_state ? 'opgeslagen' : 'nog niet ingelogd') + '</span> · ' +
      '<span class="' + (s.session.tokens ? 'ok' : 'warn') + '">tokens ' +
      (s.session.tokens ? 'aanwezig' : 'geen') + '</span>' +
      (s.dry_run ? ' · <span class="warn">dry-run</span>' : '');

    const last = s.last_run || {};
    $('last').textContent = last.at ? (last.at + (last.error ? ' (fout)' : '')) : '—';
    if (last.error) {
      $('last').innerHTML += ' <span class="err">' + last.error + '</span>';
    }

    const values = last.values || {};
    const mapping = (last.push && last.push.mapped) || {};
    const deriv = (last.push && last.push.derived) || {};
    const counts = last.counts || {};
    $('counts').textContent = counts.candidates
      ? counts.classified + ' van ' + counts.candidates + ' kandidaten geclassificeerd'
      : '';

    const rows = Object.entries(values);
    if (!rows.length) {
      $('values').innerHTML = '<tr><td colspan="6" class="muted">Geen waarden gevonden.</td></tr>';
    } else {
      $('values').innerHTML = rows.map(([key, v]) => {
        const ent = mapping[key] || '';
        const via = Object.entries(deriv)
          .filter(([, d]) => new RegExp('\\b' + key + '\\b').test(d.formula || ''))
          .map(([name]) => name);
        const target = ent
          ? '<code>' + ent + '</code>'
          : via.length
            ? '<span class="ok">via</span> ' + via.map((n) => '<code>' + n + '</code>').join(', ')
            : '<span class="muted">niet gemapt</span>';
        return '<tr><td><code>' + key + '</code></td><td>' + fmt(v.value) +
          '</td><td>' + (v.unit || '—') + '</td><td>' + (v.btw || '—') +
          '</td><td>' + (v.confidence ?? '—') + '</td><td>' + target +
          '</td></tr>';
      }).join('');
    }

    $('contexts').textContent = rows.map(([key, v]) =>
      key + ' [' + (v.source || '') + ']\n  ' + (v.context || '')).join('\n\n') || '—';

    $('push').textContent = last.push ? JSON.stringify(last.push, null, 2) : '—';

    if (!busy) {
      const logr = await fetch(BASE + 'api/logs', {cache: 'no-store'});
      $('log').textContent = await logr.text();
    }
    busy = s.busy;
    $('run').disabled = busy;
    $('discover').disabled = busy;
    $('run').textContent = busy && s.mode === 'scrape' ? 'Bezig…' : 'Nu bijwerken';
    $('discover').textContent = busy && s.mode === 'discover' ? 'Bezig…' : 'Ontdekken';
  } catch (e) {
    $('message').textContent = 'UI fout: ' + e;
    $('message').className = 'err';
  }
}

async function start(mode) {
  const r = await fetch(BASE + 'api/run?mode=' + mode, {method: 'POST'});
  const data = await r.json();
  if (!data.ok) alert(data.error || 'Kon de run niet starten');
  refresh();
}

async function loadMapping() {
  const r = await fetch(BASE + 'api/mapping', {cache: 'no-store'});
  $('mapping').value = await r.text();
}

$('run').onclick = () => start('scrape');
$('discover').onclick = () => start('discover');
$('download').onclick = () => { location.href = BASE + 'api/capture/latest.zip'; };
$('preview-run').onclick = async () => {
  const text = $('preview-input').value;
  if (!text.trim()) { $('preview-out').textContent = 'Plak eerst tekst.'; return; }
  $('preview-out').textContent = 'Bezig…';
  try {
    const r = await fetch(BASE + 'api/preview?vat=' + $('vat').value,
      {method: 'POST', body: text});
    const data = await r.json();
    $('preview-out').textContent = data.ok ? data.text : ('Fout: ' + (data.error || r.status));
  } catch (e) {
    $('preview-out').textContent = 'Fout: ' + e;
  }
};
$('save').onclick = async () => {
  const r = await fetch(BASE + 'api/mapping', {method: 'POST', body: $('mapping').value});
  const data = await r.json();
  $('saved').textContent = data.ok ? 'Opgeslagen.' : ('Fout: ' + data.error);
  $('saved').className = data.ok ? 'ok' : 'err';
  refresh();
};

loadMapping();
refresh();
setInterval(refresh, 4000);
</script>
</body>
</html>
"""


def create_app(runner: Runner, settings: Settings) -> web.Application:
    app = web.Application()

    async def index(_: web.Request) -> web.Response:
        return web.Response(text=PAGE, content_type="text/html")

    async def health(_: web.Request) -> web.Response:
        return web.Response(text="ok")

    async def status(_: web.Request) -> web.Response:
        return web.json_response(
            runner.status(), dumps=lambda obj: json.dumps(obj, default=str)
        )

    async def run(request: web.Request) -> web.Response:
        mode = request.query.get("mode", "scrape")
        if mode not in ("scrape", "discover"):
            return web.json_response({"ok": False, "error": "invalid mode"}, status=400)
        if runner.is_busy:
            return web.json_response({"ok": False, "error": "already running"}, status=409)
        import asyncio

        asyncio.create_task(runner.run(mode))
        return web.json_response({"ok": True, "started": mode})

    async def logs(_: web.Request) -> web.Response:
        return web.Response(text="\n".join(BUFFER), content_type="text/plain")

    async def preview(request: web.Request) -> web.Response:
        """Parse pasted page text and show the writes, without touching HA."""
        body = await request.text()
        if not body.strip():
            return web.json_response({"ok": False, "error": "geen tekst"}, status=400)
        if len(body) > 400_000:
            return web.json_response({"ok": False, "error": "tekst te groot"}, status=413)

        vat = request.query.get("vat")
        assume = vat if vat in ("incl", "excl") else None
        result = extract_mod.extract(
            [{"url": "preview", "text": body}], [], assume_btw=assume
        )
        try:
            text = preview_mod.render(result, settings.mapping_path)
        except Exception as exc:  # noqa: BLE001 - never break the UI
            return web.json_response({"ok": False, "error": str(exc)}, status=500)
        return web.json_response(
            {"ok": True, "text": text, "counts": result["counts"]}
        )

    async def mapping_get(_: web.Request) -> web.Response:
        ha.ensure_mapping(settings.mapping_path)
        try:
            text = settings.mapping_path.read_text(encoding="utf-8")
        except OSError as exc:
            return web.Response(text=f"# cannot read: {exc}", content_type="text/plain")
        return web.Response(text=text, content_type="text/plain")

    async def mapping_post(request: web.Request) -> web.Response:
        body = await request.text()
        try:
            parsed = yaml.safe_load(body)
        except yaml.YAMLError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        if parsed is not None and not isinstance(parsed, dict):
            return web.json_response(
                {"ok": False, "error": "top-level must be a mapping with 'entities:'"},
                status=400,
            )
        try:
            settings.mapping_path.parent.mkdir(parents=True, exist_ok=True)
            settings.mapping_path.write_text(body, encoding="utf-8")
        except OSError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=500)
        return web.json_response({"ok": True})

    async def capture_zip(_: web.Request) -> web.StreamResponse:
        latest = runner.latest_capture()
        if latest is None:
            return web.Response(text="no capture yet", status=404)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(latest.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(latest.parent))
        buffer.seek(0)
        return web.Response(
            body=buffer.getvalue(),
            content_type="application/zip",
            headers={
                "Content-Disposition": f'attachment; filename="essent-capture-{latest.name}.zip"'
            },
        )

    async def screenshot(_: web.Request) -> web.StreamResponse:
        latest = runner.latest_capture()
        if latest is None:
            return web.Response(text="no capture yet", status=404)
        images = sorted(latest.glob("page-*.png"))
        if not images:
            return web.Response(text="no screenshot", status=404)
        return web.FileResponse(Path(images[0]))

    app.router.add_get("/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/api/status", status)
    app.router.add_post("/api/run", run)
    app.router.add_get("/api/logs", logs)
    app.router.add_post("/api/preview", preview)
    app.router.add_get("/api/mapping", mapping_get)
    app.router.add_post("/api/mapping", mapping_post)
    app.router.add_get("/api/capture/latest.zip", capture_zip)
    app.router.add_get("/api/screenshot", screenshot)
    return app
