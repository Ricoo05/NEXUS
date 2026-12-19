"""Opt-in local practice launcher. The project registry alone never authorizes execution."""
from __future__ import annotations

import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import threading

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse

from .store import default_database_path


def _read(path, limit):
    with path.open("rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise ValueError("file too large")
    return json.loads(data)


def _trusted(path, digest):
    if not path.is_absolute() or not path.is_file():
        raise ValueError("missing launcher")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("launcher changed")
    return path


def catalog(store):
    if store.path.resolve() != default_database_path().resolve():
        raise ValueError("private registry only")
    setup = _read(Path.home() / ".nexus/exam-launcher.json", 8192)
    manifest = store.get_project_manifest(setup["project_id"])
    root = Path(setup["root"]).resolve(strict=True)
    if not manifest or Path(manifest["root_path"]).resolve(strict=True) != root:
        raise ValueError("project unavailable")
    library = root / "study_library"
    papers = _read(library / "subjects27/manifest.json", 65536)
    registry = _read(library / ".local-exam-site/registry.json", 131072)
    allowed = []
    for paper in papers:
        code = paper["code"]
        if not re.fullmatch("[a-z0-9]{1,12}", code):
            continue
        name = f"gate-s27-{code}-01.html"
        test_id = f"GATE2027-S27-{code.upper()}-01"
        if paper["filename"] != name or paper["testId"] != test_id or registry.get(name, {}).get("testId") != test_id:
            continue
        allowed.append(dict(code=code, subject=str(paper["subject"])[:96],
                            count=int(paper["count"]), minutes=int(paper["minutes"]),
                            submitted=(library / "responses" / (test_id + "-submission.json")).exists()))
    if not allowed:
        raise ValueError("no registered papers")
    return setup, library, allowed


def _launch(setup, library, code):
    node = _trusted(Path(setup["node"]), setup["node_sha256"])
    script = _trusted(library / "local-exam-site.mjs", setup["script_sha256"])
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "TMP",
    }}
    subprocess.run([str(node), str(script), "open", f"gate-s27-{code}-01.html"],
                   cwd=library, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=20, check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def register_exam_routes(app, store):
    lock = threading.Lock()

    def current():
        try:
            return catalog(store)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            raise HTTPException(404, "Local exam library unavailable") from None

    @app.get("/api/exams/catalog")
    def available(project_id: str):
        try:
            setup, _, papers = current()
        except HTTPException:
            return {"available": False}
        return ({"available": True, "papers": papers} if setup["project_id"] == project_id
                else {"available": False})

    @app.post("/api/exams/open/{code}")
    def launch(code: str, request: Request):
        if (request.headers.get("origin") != str(request.base_url).rstrip("/")
                or request.headers.get("x-nexus-exam") != "open"):
            raise HTTPException(403, "Use the local exam picker")
        if not lock.acquire(blocking=False):
            raise HTTPException(409, "An exam is opening")
        try:
            setup, library, papers = current()
            paper = next((p for p in papers if p["code"] == code), None)
            if not paper:
                raise HTTPException(404, "Unknown paper")
            if paper["submitted"]:
                raise HTTPException(409, "This paper has already been submitted")
            try:
                _launch(setup, library, code)
            except (OSError, ValueError, KeyError, subprocess.SubprocessError):
                raise HTTPException(503, "The local launcher is unavailable or has changed") from None
            return {"opened": True}
        finally:
            lock.release()

    @app.get("/exams/", response_class=HTMLResponse)
    def picker():
        _, _, papers = current()
        cards = "".join(
            f'<button data-code="{p["code"]}" {"disabled" if p["submitted"] else ""}>'
            f'<strong>{html.escape(p["subject"])}</strong><span>{p["count"]} questions · {p["minutes"]} min</span>'
            f'<b>{"Submitted" if p["submitted"] else "Open paper ↗"}</b></button>' for p in papers
        )
        return HTMLResponse(_PAGE.replace("@cards", cards), headers={
            "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; "
                                       "script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        })


_PAGE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>GATE CSE 2027 · NEXUS</title>
<style>
*{box-sizing:border-box}body{background:#101114;color:#fafafa;font:16px/1.5 system-ui;margin:0}
main{max-width:1040px;margin:auto;padding:5vh 5vw}small,b{color:#87dacf;letter-spacing:.04em}
h1{font-size:clamp(29px,4vw,44px);letter-spacing:-.045em;margin:10px 0}
section{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(240px,100%),1fr));gap:12px}
button{display:flex;flex-direction:column;text-align:left;padding:18px;color:inherit;background:#1a1b20;
border:1px solid #35363e;border-radius:14px;cursor:pointer;font:inherit;gap:6px}
button:hover,button:focus-visible{border-color:#87dacf;background:#1f282b}button:disabled{opacity:.6;cursor:default}
span,p{color:#bdc1ce}span,b{font-size:14px}b{padding-top:12px;margin-top:auto}p{margin:0 0 20px}
#status{position:sticky;bottom:10px;background:#182e31;border-radius:10px;padding:12px}#status:empty{display:none}
</style><main><small>NEXUS &nbsp; / &nbsp; PRIVATE PRACTICE</small><h1>GATE CSE 2027</h1>
<p>Choose a subject. The paper opens in a separate exam window. Choose timed or untimed practice there.
Finish or close your current paper before opening another.</p><section>@cards</section>
<p role="status" id="status"></p></main>
<script>
const statusLine=document.getElementById('status');
let busy=false;
document.querySelectorAll('button').forEach(btn=>btn.onclick=async()=>{
 if(busy||!confirm('Open '+btn.querySelector('strong').textContent+'? This replaces any open practice window.'))return;
 busy=true;statusLine.textContent='Opening the private exam window…';
 try{
  const res=await fetch('/api/exams/open/'+btn.dataset.code,{method:'POST',headers:{'X-Nexus-Exam':'open'}});
  statusLine.textContent=res.ok?'Paper opened. Return here after you finish.':(await res.json()).detail;
 }catch{statusLine.textContent='Reopen NEXUS and try again.'}finally{busy=false}
});
</script></html>"""
