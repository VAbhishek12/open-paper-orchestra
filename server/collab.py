"""The shared LaTeX editor: many people and the agent in one paper at the same time.

Typing is synced with Yjs, the same method most shared editors use: every change merges with the others, whatever the
order it arrives in. The server keeps one document per project in memory, saves it to disk about once a second, and has no
limit on the number of people. All document changes happen on the event loop, never in worker threads. Who may read, edit
and share a paper is decided in access.py.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote_plus, urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from orchestra import coauthor, drawio, formats
from orchestra import literature as lit
from orchestra.llm import LLM
from server import access, sync
from server import projects as pj

ROOT = Path(__file__).resolve().parent.parent
if (ROOT / "tools" / "pylib").exists():
    sys.path.append(str(ROOT / "tools" / "pylib"))  # used only when pycrdt is not installed normally
from pycrdt import Doc, Text, YMessageType, create_sync_message, handle_sync_message  # noqa: E402

SYNC, AWARENESS = int(YMessageType.SYNC), int(YMessageType.AWARENESS)
AGENT = "Agent"


def replace_text(text: Text, new: str) -> None:
    """Change only the part that differs, so other people's cursors stay in place. Yjs here counts in UTF-8 bytes."""
    old = str(text)
    if old == new:
        return
    a = 0
    while a < min(len(old), len(new)) and old[a] == new[a]:
        a += 1
    b = 0
    while b < min(len(old), len(new)) - a and old[-1 - b] == new[-1 - b]:
        b += 1
    start = len(old[:a].encode())
    gone, put = old[a:len(old) - b], new[a:len(new) - b]
    with text.doc.transaction():
        if gone:
            del text[start:start + len(gone.encode())]
        if put:
            text.insert(start, put)


class Room:
    def __init__(self, project: pj.Project):
        self.p, self.doc, self.access = project, Doc(), access.of(project.dir)
        self.people: dict[WebSocket, dict] = {}
        self.dirty, self.saver, self.busy = False, None, ""
        self.sender: WebSocket | None = None
        self.queue: asyncio.Queue = asyncio.Queue()
        disk, state = project.texts(), project.dir / "state.bin"
        if state.exists():
            try:
                self.doc.apply_update(state.read_bytes())
            except Exception:
                self.doc = Doc()
        same = state.exists() and all(str(self.text(n)) == t for n, t in disk.items())
        if not same:  # first start, or a file was changed outside the editor: begin a fresh document
            self.doc = Doc()
            for n, t in disk.items():
                self.text(n).insert(0, t) if t else self.text(n)
            project.save_meta(epoch=uuid.uuid4().hex)
            state.write_bytes(self.doc.get_update())
        self.epoch = project.meta.get("epoch") or project.save_meta(epoch=uuid.uuid4().hex)["epoch"]
        f = project.dir / "suggestions.json"
        self.suggestions: list[dict] = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
        self.subscription = self.doc.observe(self._changed)

    def text(self, name: str) -> Text:
        return self.doc.get(name, type=Text)

    def texts(self) -> dict[str, str]:
        return {n: str(self.text(n)) for n in self.p.texts()}

    # ------------------------------------------------------------ syncing
    def _changed(self, event) -> None:
        msg = bytes([SYNC, 2]) + _var(len(event.update)) + event.update
        for ws in list(self.people):
            if ws is not self.sender:
                self.people[ws]["out"].put_nowait(msg)
        self.dirty = True
        if self.saver is None or self.saver.done():
            self.saver = asyncio.get_running_loop().create_task(self._save_soon())

    async def _save_soon(self) -> None:
        await asyncio.sleep(1.0)
        self.save()

    def save(self) -> None:
        if not self.dirty:
            return
        self.dirty = False
        for n, old in self.p.texts().items():
            new = str(self.text(n))
            if new != old:
                tmp = self.p.files_dir / (n + ".saving")
                tmp.write_text(new, encoding="utf-8", newline="\n")
                tmp.replace(self.p.files_dir / n)
        (self.p.dir / "state.bin").write_bytes(self.doc.get_update())
        self.tell({"type": "saved", "time": time.time()})

    def tell(self, event: dict, but: WebSocket | None = None) -> None:
        for ws, who in list(self.people.items()):
            if ws is not but:
                who["out"].put_nowait(json.dumps(event, ensure_ascii=False))

    def tell_people(self) -> None:
        shown = ("id", "name", "color", "person")
        self.tell({"type": "people", "people": [{k: w[k] for k in shown} for w in self.people.values()]})

    def tell_access(self) -> None:
        """Somebody came in or got other rights. People who were removed lose their connection."""
        for who in self.people.values():
            if not self.access.can(who["person"], "read"):
                who["out"].put_nowait(json.dumps({"type": "removed"}))
                who["out"].put_nowait(None)
        self.tell({"type": "access"})

    def tell_files(self) -> None:
        self.tell({"type": "files", "files": self.p.files()})

    def save_suggestions(self) -> None:
        self.suggestions = self.suggestions[-80:]
        (self.p.dir / "suggestions.json").write_text(json.dumps(self.suggestions, ensure_ascii=False), encoding="utf-8")
        self.tell({"type": "suggestions", "suggestions": self.suggestions})


def _var(n: int) -> bytes:
    out = bytearray()
    while n > 127:
        out.append(128 | n & 127)
        n >>= 7
    return bytes(out + bytes([n]))


# ====================================================================== setup
router = APIRouter(prefix="/api")
_rooms: dict[str, Room] = {}
_runs: dict = {}
_builds = threading.Semaphore(int(os.environ.get("MAX_BUILDS", "2")))


def setup(runs_dir: Path, run_dir, origins: list[str], cloud_config: Path) -> APIRouter:
    _runs.update(root=runs_dir / "_projects", run_dir=run_dir, origins=origins, config=cloud_config)
    _runs["root"].mkdir(parents=True, exist_ok=True)
    return router


def _project(pid: str) -> pj.Project:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", pid) or not (_runs["root"] / pid / "files").is_dir():
        raise HTTPException(404, "paper not found")
    return pj.Project(_runs["root"], pid)


async def _room(pid: str) -> Room:
    if pid not in _rooms:
        _rooms[pid] = Room(_project(pid))
    return _rooms[pid]


def code_ok(code: str | None) -> bool:
    right = os.environ.get("EDIT_CODE")
    return not right or hmac.compare_digest((code or "").encode(), right.encode())


def may_create(x_edit_code: str | None = Header(None)) -> None:
    """Set EDIT_CODE on a public server: then only people who know it can put papers into the editor."""
    if not code_ok(x_edit_code):
        raise HTTPException(401, "This server asks for an editing code")


def may_read(pid: str, x_person: str | None = Header(None), k: str | None = Query(None)) -> str:
    """The id of a person who may open this paper. `k` is a ticket for pictures and downloads."""
    a = access.of(_project(pid).dir)
    who = a.find(x_person) or a.from_ticket(k)
    if not a.can(who, "read"):
        raise HTTPException(403, "You need an invite link from the owner to open this paper")
    return who


def _needs(what: str, message: str):
    def check(pid: str, x_person: str | None = Header(None)) -> str:
        a = access.of(_project(pid).dir)
        who = a.find(x_person)
        if not (a.can(who, what) if what in ("read", *access.RIGHTS) else who and who == a.owner):
            raise HTTPException(403, message)
        return who
    return check


def _key(x_person: str | None = Header(None)) -> str:
    if not access.good_key(x_person):
        raise HTTPException(400, "Send your own random key in the header X-Person: 32 to 64 signs from 0-9 and a-f")
    return x_person


CREATE, READ = [Depends(may_create)], [Depends(may_read)]
EDIT = [Depends(_needs("edit", "You can read this paper. The owner can give you the right to edit it."))]
OWNER = [Depends(_needs("own", "Only the owner of this paper can do this"))]


def _at_this_computer(request: Request) -> bool:
    """True for a browser on the same computer as the server, and never for a visitor who came through a proxy."""
    return (request.url.hostname in ("localhost", "127.0.0.1") and "x-forwarded-for" not in request.headers
            and bool(request.client) and request.client.host in ("127.0.0.1", "::1"))


async def _body(request: Request, limit: int) -> bytes:
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > limit:
            raise HTTPException(413, f"The file is too big: at most {limit // 1_000_000} MB")
    return bytes(data)


# =================================================================== projects
class NewProject(BaseModel):
    run: str | None = None
    format: str | None = None
    title: str = Field("Untitled paper", max_length=300)
    name: str = Field("", max_length=40)
    color: str = Field("", max_length=7)


def _new_id() -> str:
    return time.strftime("%Y%m%d-") + uuid.uuid4().hex[:10]


def _card(p: pj.Project) -> dict:
    m = p.meta
    return {"id": p.id, "title": p.title(), "format": m.get("format"), "run": m.get("run"), "created": m.get("created"),
            "changed": max((f.stat().st_mtime for f in p.files_dir.iterdir()), default=0), "pdf": p.pdf().exists(),
            "editors": len(_rooms[p.id].people) if p.id in _rooms else 0}


@router.get("/formats")
def all_formats():
    return formats.public()


@router.get("/projects")
def list_projects(request: Request, x_person: str | None = Header(None)):
    """The papers this person may open. Papers without an owner are shown only on the server's own computer."""
    here, out = _at_this_computer(request), []
    for d in _runs["root"].iterdir():
        if (d / "files" / "main.tex").exists():
            a = access.of(d)
            who = a.find(x_person)
            if who or (not a.owner and here):
                out.append({**_card(pj.Project(_runs["root"], d.name)), "owner": who == a.owner or not a.owner,
                            "edit": a.can(who, "edit") or not a.owner})
    return sorted(out, key=lambda c: -c["changed"])


@router.post("/projects", dependencies=CREATE)
async def create_project(req: NewProject, request: Request, key: str = Depends(_key)):
    """From a finished run (one editable copy per run and owner), or an empty paper in a chosen format."""
    if req.run:
        run = _runs["run_dir"](req.run)
        if not (run / "paper_final.tex").exists():
            raise HTTPException(409, "This paper is not finished yet")
        p = pj.Project(_runs["root"], "paper-" + re.sub(r"[^A-Za-z0-9_-]", "-", req.run)[:60])
        if (p.files_dir / "main.tex").exists():
            a = access.of(p.dir)
            if a.find(key):
                return _card(p)
            if a.owner or not _at_this_computer(request):  # this copy belongs to somebody else
                p = pj.Project(_runs["root"], f"{p.id}-{uuid.uuid4().hex[:8]}")
        if not (p.files_dir / "main.tex").exists():
            info = pj.from_run(run, p.files_dir)
            p.save_meta(**info, run=req.run, created=time.strftime("%Y-%m-%d %H:%M"))
            if (run / "paper_final.pdf").exists():
                shutil.copy(run / "paper_final.pdf", p.pdf())
            p.snapshot("As written by the agents", AGENT)
        access.of(p.dir).own(key, req.name, req.color)
        return _card(p)
    fmt = formats.get(req.format)
    p = pj.Project(_runs["root"], _new_id())
    (p.files_dir / "figures").mkdir(parents=True)
    formats.copy_files(fmt, p.files_dir)
    title = re.sub(r"[\\{}%$#&_^~]", "", req.title)
    names = ("Introduction", "Related Work", "Method", "Experiments", "Conclusion")
    body = "\n\n".join(f"\\section{{{s}}}\nWrite here." for s in names)
    tex = fmt.template.replace("<<TITLE>>", title).replace("<<ABSTRACT>>", "Write the abstract here.")
    (p.files_dir / "main.tex").write_text(tex.replace("<<BODY>>", body), encoding="utf-8", newline="\n")
    (p.files_dir / "references.bib").write_text("", encoding="utf-8")
    p.save_meta(title=title, format=fmt.id, created=time.strftime("%Y-%m-%d %H:%M"))
    p.snapshot("New paper", "You")
    access.of(p.dir).own(key, req.name, req.color)
    return _card(p)


@router.post("/projects/import", dependencies=CREATE)
async def import_project(request: Request, key: str = Depends(_key)):
    """Open a .zip, for example one downloaded from Overleaf."""
    data = await _body(request, pj.MAX_PROJECT)
    p = pj.Project(_runs["root"], _new_id())
    try:
        info = await asyncio.to_thread(pj.from_zip, data, p.files_dir)
    except ValueError:
        shutil.rmtree(p.dir, ignore_errors=True)
        raise
    p.save_meta(**info, created=time.strftime("%Y-%m-%d %H:%M"))
    p.snapshot("Opened from a zip", "You")
    access.of(p.dir).own(key, "")
    return _card(p)


@router.get("/projects/{pid}")
async def get_project(pid: str, who: str = Depends(may_read)):
    room = await _room(pid)
    p = room.p
    pages = 0
    if p.pdf().is_file():
        import pymupdf
        with pymupdf.open(p.pdf()) as doc:
            pages = doc.page_count
    return {**_card(p), "files": p.files(), "build": p.meta.get("build"), "pages": pages, "suggestions": room.suggestions,
            "busy": room.busy, "agent_chat": p.meta.get("chat") or [], "me": room.access.card(who),
            "ticket": room.access.ticket(who)}


# ===================================================================== people
class Enter(BaseModel):
    link: str = Field("", max_length=100)
    name: str = Field("", max_length=40)
    color: str = Field("", max_length=7)
    take_over: bool = False


@router.post("/projects/{pid}/enter")
async def enter(pid: str, body: Enter, request: Request, key: str = Depends(_key)):
    """Come into a paper. With the invite link a new person can read; the owner decides about the rest."""
    p = _project(pid)
    a, here = access.of(p.dir), _at_this_computer(request)
    who, new = a.find(key), False
    if here and (body.take_over or not a.owner):  # papers from before there were owners, or a browser that lost its key
        who, new = a.own(key, body.name, body.color), True
    elif not who and a.link_ok(body.link):
        who, new = a.add(key, body.name, body.color), True
    if not who:
        return {"me": None, "can_take_over": here}
    if new and pid in _rooms:
        _rooms[pid].tell({"type": "joined", "name": a.people[who]["name"], "person": who})
        _rooms[pid].tell_access()
    return {"me": a.card(who), "can_take_over": here}


@router.get("/projects/{pid}/people")
async def people(pid: str, who: str = Depends(may_read)):
    room = await _room(pid)
    a, here = room.access, {w["person"] for w in room.people.values()}
    listed = sorted((a.card(i) for i in a.people), key=lambda c: (not c["owner"], c["name"].lower()))
    return {"me": a.card(who), "people": [{**c, "here": c["id"] in here} for c in listed],
            "link": a.link if a.can(who, "share") else None}


class Rights(BaseModel):
    edit: bool | None = None
    share: bool | None = None


@router.post("/projects/{pid}/people/{person}", dependencies=OWNER)
async def set_rights(pid: str, person: str, body: Rights):
    room = await _room(pid)
    if person not in room.access.people or person == room.access.owner:
        raise HTTPException(404, "This person is not in the paper, or is the owner")
    room.access.allow(person, **body.model_dump(exclude_none=True))
    room.tell_access()
    return room.access.card(person)


@router.delete("/projects/{pid}/people/{person}", dependencies=OWNER)
async def remove_person(pid: str, person: str):
    room = await _room(pid)
    if person not in room.access.people or person == room.access.owner:
        raise HTTPException(404, "This person is not in the paper, or is the owner")
    room.access.remove(person)
    room.tell_access()
    return {"ok": True, "link": room.access.link}


@router.post("/projects/{pid}/link", dependencies=OWNER)
async def new_link(pid: str):
    """A new invite link. The old one stops working; people who are in already stay."""
    room = await _room(pid)
    room.access.new_link()
    room.tell_access()
    return {"link": room.access.link}


@router.post("/projects/{pid}/ask-to-edit")
async def ask_to_edit(pid: str, who: str = Depends(may_read)):
    room = await _room(pid)
    if not room.access.can(who, "edit"):
        room.access.people[who]["asks"] = True
        room.access.save()
        room.tell({"type": "asks", "name": room.access.people[who]["name"], "person": who})
        room.tell_access()
    return {"ok": True}


# ====================================================================== files
@router.get("/projects/{pid}/files/{path:path}", dependencies=READ)
async def read_file(pid: str, path: str):
    p = _project(pid)
    f = p.path(path)
    if not f.is_file():
        raise HTTPException(404, "file not found")
    if pid in _rooms:
        _rooms[pid].save()
    kind = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".pdf": "application/pdf"}.get(f.suffix.lower())
    return FileResponse(f, media_type=kind or "text/plain; charset=utf-8", headers={"Cache-Control": "no-cache"},
                        filename=f.name if f.suffix == ".drawio" else None)


@router.put("/projects/{pid}/files/{path:path}", dependencies=EDIT)
async def write_file(pid: str, path: str, request: Request):
    """Add or replace a file. A .drawio file is also exported to the picture the paper uses."""
    room = await _room(pid)
    f = room.p.path(path)
    data = await _body(request, pj.MAX_FILE)
    files = room.p.files()
    if len(files) >= pj.MAX_FILES or sum(x["size"] for x in files) + len(data) > pj.MAX_PROJECT:
        raise HTTPException(413, "This paper has too many or too big files")
    f.parent.mkdir(parents=True, exist_ok=True)
    note = ""
    if f.suffix.lower() in pj.EDITABLE:
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
        if not f.exists():
            f.write_text("", encoding="utf-8")
        replace_text(room.text(path), text)
        room.dirty = True
        room.save()
    else:
        f.write_bytes(data)
        if f.suffix.lower() == ".drawio":
            done = await asyncio.to_thread(drawio.export, f, f.with_suffix(".png"))
            note = "" if done else "The .drawio file is saved, but this server has no draw.io app. Upload the .png too."
    room.tell_files()
    return {"ok": True, "note": note, "files": room.p.files()}


@router.delete("/projects/{pid}/files/{path:path}", dependencies=EDIT)
async def delete_file(pid: str, path: str):
    room = await _room(pid)
    f = room.p.path(path)
    if path == "main.tex":
        raise HTTPException(400, "main.tex is the paper itself and cannot be deleted")
    if f.is_file():
        room.save()
        room.p.snapshot(f"Before deleting {path}", "You")
        if f.suffix.lower() in pj.EDITABLE:
            replace_text(room.text(path), "")
        f.unlink()
    room.tell_files()
    return {"ok": True, "files": room.p.files()}


@router.get("/projects/{pid}/overleaf.zip", dependencies=READ)
async def project_zip(pid: str):
    room = await _room(pid)
    room.save()
    return _zip(await asyncio.to_thread(pj.overleaf_zip, room.p.files_dir), room.p.title())


def _zip(data: bytes, title: str) -> Response:
    name = re.sub(r"[^A-Za-z0-9]+", "-", title).strip("-")[:60] or "paper"
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


# ====================================================================== build
class Who(BaseModel):
    name: str = Field("Someone", max_length=40)


@router.post("/projects/{pid}/build", dependencies=EDIT)
async def build(pid: str, who: Who):
    room = await _room(pid)
    if room.busy == "build":
        raise HTTPException(409, "The PDF is being built already")
    room.save()
    before, room.busy = room.busy, "build"
    room.tell({"type": "building", "name": who.name})

    def work():
        with _builds:
            return room.p.build()
    try:
        res = await asyncio.to_thread(work)
    finally:
        room.busy = before
    if res["ok"]:
        room.p.snapshot("PDF built", who.name)
    room.tell({"type": "build", "build": res})
    return res


@router.get("/projects/{pid}/paper.pdf", dependencies=READ)
def pdf(pid: str):
    f = _project(pid).pdf()
    if not f.is_file():
        raise HTTPException(404, "no PDF yet")
    return FileResponse(f, media_type="application/pdf", headers={"Cache-Control": "no-cache"})


@lru_cache(maxsize=96)
def page_png(path: str, mtime: float, page: int, dpi: int = 120) -> bytes:
    """One PDF page as a picture. Phones cannot show a PDF inside a page, and pictures always work."""
    import pymupdf
    with pymupdf.open(path) as doc:
        if not 1 <= page <= doc.page_count:
            raise HTTPException(404, "no such page")
        return doc[page - 1].get_pixmap(dpi=dpi).tobytes("png")


@router.get("/projects/{pid}/pages/{page}.png", dependencies=READ)
def project_page(pid: str, page: int):
    f = _project(pid).pdf()
    if not f.is_file():
        raise HTTPException(404, "no PDF yet")
    return Response(page_png(str(f), f.stat().st_mtime, page, 144), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=3600"})


class Spot(BaseModel):
    page: int
    x: float = Field(..., ge=0, le=1)
    y: float = Field(..., ge=0, le=1)


@lru_cache(maxsize=12)
def _map(path: str, mtime: float, texts: tuple) -> sync.Map:
    import pymupdf
    with pymupdf.open(path) as doc:
        return sync.Map(doc, dict(texts))


async def _both_ways(pid: str) -> sync.Map:
    room = await _room(pid)
    f = room.p.pdf()
    if not f.is_file():
        raise HTTPException(404, "no PDF yet")
    return await asyncio.to_thread(_map, str(f), f.stat().st_mtime, tuple(sorted(room.texts().items())))


@router.post("/projects/{pid}/locate", dependencies=READ)
async def locate(pid: str, spot: Spot):
    """The word in the text behind a place in the PDF."""
    return (await _both_ways(pid)).to_text(spot.page, spot.x, spot.y) or {"line": None}


class Cursor(BaseModel):
    file: str = Field(..., max_length=200)
    line: int = Field(..., ge=1)
    column: int = Field(0, ge=0)


@router.post("/projects/{pid}/show", dependencies=READ)
async def show_in_pdf(pid: str, at: Cursor):
    """The place in the PDF that belongs to a word in the text."""
    return (await _both_ways(pid)).to_pdf(at.file, at.line, at.column) or {"page": None}


@router.get("/share")
def share(request: Request):
    """What another person needs to open a paper. The address in this network is told only to this computer itself."""
    out = {"needs_code": bool(os.environ.get("EDIT_CODE")), "network": None}
    if _at_this_computer(request):
        port = request.url.port or 80
        with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # sends nothing; only asks which address this computer would use
            ip = s.getsockname()[0]
            with socket.create_connection((ip, port), timeout=0.4):
                out["network"] = f"http://{ip}:{port}"
    return out


# ================================================================== versions
@router.get("/projects/{pid}/versions", dependencies=READ)
async def versions(pid: str):
    return (await _room(pid)).p.versions()


class Label(Who):
    label: str = Field("Saved by hand", max_length=120)


@router.post("/projects/{pid}/versions", dependencies=EDIT)
async def save_version(pid: str, body: Label):
    room = await _room(pid)
    room.save()
    v = room.p.snapshot(body.label, body.name)
    room.tell({"type": "versions"})
    return {"saved": bool(v), "version": v}


@router.get("/projects/{pid}/versions/{vid}/diff", dependencies=READ)
async def version_diff(pid: str, vid: str):
    room = await _room(pid)
    return {"diff": pj.diff(room.p.version(vid)["files"], room.texts())}


@router.post("/projects/{pid}/versions/{vid}/restore", dependencies=EDIT)
async def restore(pid: str, vid: str, who: Who):
    """Go back to an earlier version. The text of now is kept as a version first, so this can be undone too."""
    room = await _room(pid)
    v = room.p.version(vid)
    room.save()
    room.p.snapshot("Before going back", who.name)
    for n, t in v["files"].items():
        f = room.p.path(n)
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("", encoding="utf-8")
        replace_text(room.text(n), t)
    room.dirty = True
    room.save()
    room.p.snapshot(f"Went back to: {v['label']}", who.name)
    room.tell_files()
    room.tell({"type": "versions"})
    return {"ok": True}


# ================================================================= the agent
class AgentAsk(Who):
    mode: str = "ask"
    message: str = Field("", max_length=4000)
    selection: str = Field("", max_length=20_000)


def _material(p: pj.Project) -> tuple[str, str]:
    run = p.meta.get("run")
    if not run:
        return "", ""
    try:
        d = _runs["run_dir"](run) / "inputs"
    except HTTPException:
        return "", ""
    read = lambda n: (d / n).read_text(encoding="utf-8") if (d / n).exists() else ""  # noqa: E731
    return read("idea.md"), read("experimental_log.md")


@router.post("/projects/{pid}/agent", dependencies=EDIT)
async def ask_agent(pid: str, body: AgentAsk):
    room = await _room(pid)
    if body.mode not in coauthor.MODES:
        raise HTTPException(400, "unknown task for the agent")
    if body.mode == "ask" and not body.message.strip():
        raise HTTPException(400, "Write what the agent should do")
    if room.busy == "agent":
        raise HTTPException(409, "The agent is still working on the last request")
    room.save()
    p, texts = room.p, room.texts()
    keys = {e["bibkey"] for n, t in texts.items() if n.endswith(".bib") for e in pj.bib_entries(t)}
    idea, log = _material(p)
    changes = ""
    if body.mode == "changes":
        old = p.versions()
        base = next((v for v in old if v["id"] == p.meta.get("checked")), old[-1] if old else None)
        changes = pj.diff(p.version(base["id"])["files"], texts) if base else ""
        if not changes:
            return {"reply": "Nothing changed since my last check.", "edits": [], "refused": []}
    fmt = formats.FORMATS.get(p.meta.get("format") or "")
    cfg = json.loads(_runs["config"].read_text(encoding="utf-8"))
    llm = LLM(cfg["models"]["editor"], temperature=0.2, max_tokens=9000, timeout=240, role="editor")
    room.busy = "agent"
    room.tell({"type": "agent", "busy": True, "name": body.name, "mode": body.mode})
    ask = {"check": "Check the whole paper", "changes": "Check what people changed", "fix": "Repair the build error"}.get(
        body.mode, body.message.strip())
    try:
        res = await asyncio.to_thread(
            coauthor.suggest, llm, body.mode, {n: t for n, t in texts.items() if n.endswith(".tex")}, keys, ask=body.message,
            selection=body.selection, idea=idea, log=log, changes=changes, errors=(p.meta.get("build") or {}).get("errors"),
            rules=formats.writing_rules(fmt))
    except Exception as e:
        room.tell({"type": "agent", "busy": False})
        raise HTTPException(503, "The free models did not answer just now. Please try again in a minute. "
                                 f"({str(e)[:160]})") from e
    finally:
        room.busy = ""
    for e in res["edits"]:
        room.suggestions.append({**e, "id": uuid.uuid4().hex[:10], "status": "open", "for": body.name, "task": ask[:120],
                                 "time": time.time()})
    if body.mode == "changes":
        v = p.snapshot("Checked by the agent", AGENT) or p.versions()[0]
        p.save_meta(checked=v["id"])
    chat = (p.meta.get("chat") or [])[-39:] + [
        {"name": body.name, "ask": ask[:600], "reply": res["reply"], "edits": len(res["edits"]), "refused": len(res["refused"]),
         "time": time.time(), "model": llm.last_spec}]
    p.save_meta(chat=chat)
    room.save_suggestions()
    room.tell({"type": "agent", "busy": False, "chat": chat})
    return {**res, "model": llm.last_spec}


@router.post("/projects/{pid}/suggestions/{sid}/{action}", dependencies=EDIT)
async def decide(pid: str, sid: str, action: str, who: Who):
    """accept, reject or undo one suggestion. "all" as the id means every open one."""
    room = await _room(pid)
    todo = [s for s in room.suggestions if s["id"] == sid or (sid == "all" and s["status"] == "open")]
    if action not in ("accept", "reject", "undo") or (not todo and sid != "all"):
        raise HTTPException(404, "suggestion not found")
    if action == "accept" and todo:
        room.save()
        room.p.snapshot("Before the agent's changes", who.name)
    failed = 0
    for s in todo:
        if action == "reject":
            s["status"] = "rejected"
            continue
        if (s["status"] != "open") if action == "accept" else (s["status"] != "accepted"):
            continue
        old, new = (s["find"], s["replace"]) if action == "accept" else (s["replace"], s["find"])
        text = room.text(s["file"])
        now = str(text)
        if not old or now.count(old) != 1:
            failed += 1
            if action == "accept":
                s["status"] = "outdated"
            continue
        replace_text(text, now.replace(old, new))
        s["status"], s["by"] = ("accepted" if action == "accept" else "undone"), who.name
    room.save()
    room.save_suggestions()
    if failed and len(todo) == 1:
        raise HTTPException(409, "Someone changed this text in the meantime, so it could not be used. Ask the agent again."
                            if action == "accept" else "This text was changed again, so it cannot be undone alone. Use Versions.")
    return {"ok": True, "failed": failed}


class NewFormat(Who):
    format: str


@router.post("/projects/{pid}/format", dependencies=EDIT)
async def set_format(pid: str, body: NewFormat):
    """Move the paper to another conference or journal format."""
    room = await _room(pid)
    fmt = formats.get(body.format)
    room.save()
    texts = room.texts()
    papers = [e for n, t in texts.items() if n.endswith(".bib") for e in pj.bib_entries(t)]
    new = pj.change_format(texts["main.tex"], fmt, papers, room.p.files_dir / "figures")
    room.p.snapshot("Before changing the format", body.name)
    formats.copy_files(fmt, room.p.files_dir)
    replace_text(room.text("main.tex"), new)
    room.save()
    room.p.save_meta(format=fmt.id)
    room.p.snapshot(f"Changed to {fmt.name}", body.name)
    room.tell_files()
    room.tell({"type": "format", "format": fmt.id})
    return {"ok": True, "format": fmt.id, "rule": fmt.rule, "note": fmt.note}


# ================================================================ references
@router.get("/search")
def search_papers(q: str):
    """arXiv, OpenAlex, Crossref and Semantic Scholar in one search. Google Scholar only as a link: programs may not search it."""
    q = q.strip()[:300]
    if len(q) < 3:
        raise HTTPException(400, "Write a few words to search for")
    refs = lit.parse_references(q) if re.search(r"10\.\d{4,9}/|arxiv", q, flags=re.I) else []
    hit = [p for p in (lit.find_reference(r) for r in refs[:1]) if p]
    papers = hit or lit.search(q, 8, patience=10)  # a person is waiting, so late answers are left out
    return {"papers": [{"title": p["title"], "authors": p.get("authors", [])[:6], "year": p.get("year"), "venue": p.get("venue"),
                        "abstract": (p.get("abstract") or "")[:700], "citations": p.get("citations"), "arxiv": p.get("arxiv"),
                        "doi": p.get("doi"), "scholar": lit.scholar_url(p["title"])} for p in papers[:20]],
            "scholar": "https://scholar.google.com/scholar?q=" + quote_plus(q)}


class AddPaper(BaseModel):
    title: str = Field("", max_length=500)
    authors: list[str] = []
    year: int | None = None
    venue: str | None = None
    arxiv: str | None = None
    doi: str | None = None
    bibtex: str = Field("", max_length=60_000)


@router.post("/projects/{pid}/cite", dependencies=EDIT)
async def add_reference(pid: str, body: AddPaper):
    """Put a paper into references.bib and give back its key. `bibtex` takes entries pasted from Google Scholar."""
    room = await _room(pid)
    if not room.p.path("references.bib").exists():
        room.p.path("references.bib").write_text("", encoding="utf-8")
    bib = str(room.text("references.bib"))
    have = pj.bib_entries(bib)
    used, keys, added = {e["bibkey"] for e in have}, [], ""
    if body.bibtex.strip():
        entries = [e for e in re.split(r"(?m)^\s*(?=@\w+\s*\{)", body.bibtex) if e.strip().startswith("@")]
        if not entries:
            raise HTTPException(400, "This is not BibTeX. In Google Scholar press Cite, then BibTeX, and copy the text.")
        for e in entries:
            info = (pj.bib_entries(e) or [{}])[0]
            same = next((h for h in have if info.get("title") and lit.title_ratio(h["title"], info["title"]) > 93), None)
            if same:
                keys.append(same["bibkey"])
            elif info.get("bibkey") and info["bibkey"] not in used and pj._braced(e, e.index("{")):
                used.add(info["bibkey"])
                keys.append(info["bibkey"])
                added += e.strip() + "\n\n"
    elif body.title:
        same = next((h for h in have if lit.title_ratio(h["title"], body.title) > 93), None)
        if same:
            keys.append(same["bibkey"])
        else:
            p = body.model_dump()
            p["bibkey"] = lit.make_bibkey(p, used)
            keys.append(p["bibkey"])
            added = lit.to_bibtex(p) + "\n"
    if added:
        replace_text(room.text("references.bib"), bib.rstrip() + ("\n\n" if bib.strip() else "") + added)
        room.save()
        room.tell_files()
    return {"keys": keys, "added": bool(added)}


# =============================================================== live typing
def _origin_ok(ws: WebSocket) -> bool:
    """Only this site (or an allowed dashboard) may open the live connection, not any page in the visitor's browser."""
    origin = ws.headers.get("origin")
    return not origin or origin.rstrip("/") in _runs["origins"] or urlparse(origin).netloc == ws.headers.get("host")


@router.websocket("/projects/{pid}/live")
async def live(ws: WebSocket, pid: str):
    if not _origin_ok(ws):
        await ws.close(4403)
        return
    await ws.accept()
    try:
        room = await _room(pid)
        hello = json.loads(await asyncio.wait_for(ws.receive_text(), 15))
    except (HTTPException, ValueError, KeyError, asyncio.TimeoutError, WebSocketDisconnect):
        await ws.close(4404)
        return
    person = room.access.find(str(hello.get("person") or ""))
    if not room.access.can(person, "read"):
        await ws.send_text(json.dumps({"type": "removed"}))
        await ws.close(4403)
        return
    if hello.get("epoch") and hello["epoch"] != room.epoch:
        await ws.send_text(json.dumps({"type": "reload"}))
        await ws.close()
        return
    room.access.rename(person, str(hello.get("name") or ""), str(hello.get("color") or ""))
    card = room.access.card(person)
    me = {"id": int(hello.get("client") or 0), "name": card["name"], "color": card["color"], "person": person,
          "out": asyncio.Queue(), "cursor": None}
    others = [w["cursor"] for w in room.people.values() if w["cursor"]]
    room.people[ws] = me
    me["out"].put_nowait(json.dumps({"type": "welcome", "epoch": room.epoch}))
    me["out"].put_nowait(bytes(create_sync_message(room.doc)))
    for c in others:
        me["out"].put_nowait(c)
    room.tell_people()

    async def send():
        while True:
            m = await me["out"].get()
            if m is None:
                await ws.close(4403)
                return
            await (ws.send_bytes(m) if isinstance(m, bytes) else ws.send_text(m))
    sender = asyncio.create_task(send())
    try:
        while True:
            m = await ws.receive()
            if m["type"] == "websocket.disconnect":
                break
            data = m.get("bytes")
            if not data or len(data) > 5_000_000 or not room.access.can(person, "read"):
                continue
            if data[0] == SYNC:
                if data[1:2] != b"\0" and not room.access.can(person, "edit"):
                    continue  # a reader may ask for the text (0), but not send changes (1 and 2)
                room.sender = ws
                try:
                    reply = handle_sync_message(data[1:], room.doc)
                finally:
                    room.sender = None
                if reply:
                    me["out"].put_nowait(bytes(reply))
            elif data[0] == AWARENESS:
                me["cursor"] = data
                for w, who in room.people.items():
                    if w is not ws:
                        who["out"].put_nowait(data)
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        sender.cancel()
        room.people.pop(ws, None)
        room.tell({"type": "left", "client": me["id"]})
        room.tell_people()
        room.save()
        if not room.people and room.busy == "":
            _rooms.pop(pid, None)  # the next visitor loads it from disk again
