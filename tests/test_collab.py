"""The shared editor: live typing, the agent's suggestions, versions, formats and the Overleaf zip."""
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from orchestra import coauthor, formats
from orchestra.latex import find_engine
from server import app as srv
from server import collab
from server import projects as pj

pycrdt = pytest.importorskip("pycrdt")


OWNER, GUEST, STRANGER = "a" * 64, "b" * 64, "c" * 64  # the personal keys of three browsers


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setitem(collab._runs, "root", tmp_path / "_projects")
    (tmp_path / "_projects").mkdir()
    collab._rooms.clear()
    with TestClient(srv.app, headers={"X-Person": OWNER}) as c:
        yield c
    collab._rooms.clear()


@pytest.fixture()
def paper(client):
    return client.post("/api/projects", json={"run": "sample-cloud"}).json()["id"]


class Person:
    """A browser tab: its own copy of the document, synced over the live connection."""

    def __init__(self, ws, name, key=OWNER):
        self.ws, self.doc, self.name, self.events = ws, pycrdt.Doc(), name, []
        ws.send_text(json.dumps({"type": "hello", "name": name, "color": "#112233", "client": self.doc.client_id,
                                 "person": key}))
        self.until("welcome")
        ws.send_bytes(bytes(pycrdt.create_sync_message(self.doc)))
        while not self.text():
            self.read()

    def read(self):
        m = self.ws.receive()
        if m.get("text"):
            self.events.append(json.loads(m["text"]))
            return self.events[-1]["type"]
        if m["bytes"][0] == 0:
            pycrdt.handle_sync_message(m["bytes"][1:], self.doc)
        return "sync"

    def until(self, kind):
        while self.read() != kind:
            pass
        return next(e for e in reversed(self.events) if e["type"] == kind) if kind != "sync" else None

    def text(self, name="main.tex"):
        return str(self.doc.get(name, type=pycrdt.Text))

    def type(self, after, words):
        before = self.doc.get_state()
        t = self.doc.get("main.tex", type=pycrdt.Text)
        t.insert(len(str(t)[:str(t).index(after) + len(after)].encode()), words)
        self.ws.send_bytes(bytes(pycrdt.create_update_message(self.doc.get_update(before))))


def test_two_people_type_at_the_same_time(client, paper):
    url = f"/api/projects/{paper}/live"
    with client.websocket_connect(url) as a, client.websocket_connect(url) as b:
        ann, bob = Person(a, "Ann"), Person(b, "Bob")
        assert ann.text() == bob.text() and "\\documentclass" in ann.text()
        ann.type("\\begin{abstract}\n", "Café α→β says Ann. ")
        bob.type("\\section{Introduction}\n", "Bob adds this. ")
        for p, words in ((ann, "Bob adds this."), (bob, "says Ann.")):
            while words not in p.text():
                p.read()
        assert ann.text() == bob.text()
        assert "Café α→β says Ann. " in ann.text()
    assert "Bob adds this." in client.get(f"/api/projects/{paper}/files/main.tex").text  # saved on disk
    assert client.get(f"/api/projects/{paper}").json()["editors"] == 0


def test_any_number_of_people(client, paper):
    socks = [client.websocket_connect(f"/api/projects/{paper}/live") for _ in range(12)]
    people = [Person(s.__enter__(), f"P{i}") for i, s in enumerate(socks)]
    people[0].type("\\begin{abstract}\n", "Hello all. ")
    for p in people[1:]:
        while "Hello all." not in p.text():
            p.read()
    for s in socks:
        s.__exit__(None, None, None)


def test_old_tab_after_a_restart_is_told_to_reload(client, paper):
    with client.websocket_connect(f"/api/projects/{paper}/live") as ws:
        ws.send_text(json.dumps({"name": "Old", "person": OWNER, "epoch": "something-old"}))
        assert json.loads(ws.receive_text())["type"] == "reload"


def test_other_websites_cannot_connect(client, paper):
    with pytest.raises(Exception), client.websocket_connect(  # noqa: B017
            f"/api/projects/{paper}/live", headers={"origin": "https://evil.example"}) as ws:
        ws.receive_text()


def test_replace_text_counts_bytes():
    for old, new in (("a α b", "a α c"), ("αβγ", "αγ"), ("", "é"), ("aaa", "aa"), ("x😀y", "x😀😀y"), ("ab", "")):
        d = pycrdt.Doc()
        t = d.get("t", type=pycrdt.Text)
        if old:
            t.insert(0, old)
        collab.replace_text(t, new)
        assert str(t) == new


# ----------------------------------------------------------------- the agent
def agent_says(monkeypatch, answer):
    class Fake:
        last_spec = "test:model"
        prompts = []

        def __init__(self, *a, **k):
            pass

        def chat_json(self, prompt, **k):
            Fake.prompts.append(prompt)
            return answer
    monkeypatch.setattr(collab, "LLM", Fake)
    return Fake


def test_agent_suggests_and_people_decide(client, paper, monkeypatch):
    tex = client.get(f"/api/projects/{paper}/files/main.tex").text
    s = tex.index("\\section{Introduction}") + 24
    old = tex[s:s + 60]
    agent_says(monkeypatch, {"reply": "Found one.", "edits": [
        {"file": "main.tex", "find": old, "replace": "CLEARER " + old, "why": "clearer"},
        {"file": "main.tex", "find": old, "replace": old + " It wins by 98.76 points.", "why": "invented"},
        {"file": "main.tex", "find": old, "replace": old + " \\citep{nobody2020}", "why": "unknown paper"},
        {"file": "main.tex", "find": "text that is not there", "replace": "x", "why": ""}]})
    r = client.post(f"/api/projects/{paper}/agent", json={"mode": "check", "name": "Ann"}).json()
    assert len(r["edits"]) == 1 and len(r["refused"]) == 3
    assert client.get(f"/api/projects/{paper}/files/main.tex").text == tex  # nothing changes before a person says yes
    sid = client.get(f"/api/projects/{paper}").json()["suggestions"][0]["id"]
    assert client.post(f"/api/projects/{paper}/suggestions/{sid}/accept", json={"name": "Ann"}).status_code == 200
    assert "CLEARER " in client.get(f"/api/projects/{paper}/files/main.tex").text
    assert client.post(f"/api/projects/{paper}/suggestions/{sid}/undo", json={"name": "Bob"}).status_code == 200
    assert client.get(f"/api/projects/{paper}/files/main.tex").text == tex


def test_agent_checks_what_people_changed(client, paper, monkeypatch):
    fake = agent_says(monkeypatch, {"reply": "ok", "edits": []})
    assert "Nothing changed" in client.post(f"/api/projects/{paper}/agent", json={"mode": "changes"}).json()["reply"]
    tex = client.get(f"/api/projects/{paper}/files/main.tex").text
    tex = tex.replace("\\section{Introduction}", "\\section{Intro by Bob}")
    client.put(f"/api/projects/{paper}/files/main.tex", content=tex.encode())
    client.post(f"/api/projects/{paper}/agent", json={"mode": "changes"})
    assert "+\\section{Intro by Bob}" in fake.prompts[-1] and "-\\section{Introduction}" in fake.prompts[-1]
    assert "Nothing changed" in client.post(f"/api/projects/{paper}/agent", json={"mode": "changes"}).json()["reply"]


def test_vet_keeps_latex_whole():
    t = {"main.tex": "We test \\textbf{one} thing here. It gets 75.6 points."}
    assert coauthor.vet({"find": "\\textbf{one} thing", "replace": "\\textbf{one thing"}, t, set(), {"75.6"}, True)[0]
    assert coauthor.vet({"find": "one} thing here.", "replace": "one} thing there."}, t, set(), {"75.6"}, True) == ("", "")
    bad, warn = coauthor.vet({"find": "gets 75.6 points", "replace": "gets 91.2 points"}, t, set(), {"75.6"}, False)
    assert not bad and "91.2" in warn


# ------------------------------------------------------ versions, files, zip
def test_go_back_to_a_version(client, paper):
    url = f"/api/projects/{paper}"
    tex = client.get(f"{url}/files/main.tex").text
    client.put(f"{url}/files/main.tex", content=b"everything is gone")
    first = client.get(f"{url}/versions").json()[-1]
    assert "-\\documentclass" in client.get(f"{url}/versions/{first['id']}/diff").json()["diff"]
    client.post(f"{url}/versions/{first['id']}/restore", json={"name": "Ann"})
    assert client.get(f"{url}/files/main.tex").text == tex


@pytest.mark.parametrize("name", ["../secret.tex", "a/../../x.tex", "C:/x.tex", "run.exe", ".env", "figures/.hid.tex", "x.html"])
def test_file_names_stay_inside(name):
    with pytest.raises(ValueError):
        pj.safe_name(name)


@pytest.mark.skipif(not find_engine(), reason="no LaTeX on this machine")
def test_a_new_empty_paper_builds(client):
    """An IEEE paper without any citation used to fail, because its reference list was empty."""
    pid = client.post("/api/projects", json={"format": "ieee", "title": "T"}).json()["id"]
    res = client.post(f"/api/projects/{pid}/build", json={"name": "Ann"}).json()
    assert res["ok"], res["errors"]
    assert client.get(f"/api/projects/{pid}").json()["pages"] == 1
    assert client.get(f"/api/projects/{pid}/pages/1.png").content.startswith(b"\x89PNG")


@pytest.mark.parametrize("tex", ["\\input{/etc/passwd}", "\\input{../../.env}", "\\write18{dir}", "\\verbatiminput{C:/Users/x}"])
def test_build_refuses_files_outside(client, tex):
    pid = client.post("/api/projects", json={"format": "plain", "title": "T"}).json()["id"]
    client.put(f"/api/projects/{pid}/files/main.tex", content=tex.encode())
    r = client.post(f"/api/projects/{pid}/build", json={"name": "A"}).json()
    assert not r["ok"] and "outside the paper" in r["errors"][0]["message"]


def test_overleaf_zip_opens_again(client, paper):
    for url in (f"/api/projects/{paper}/overleaf.zip", "/api/runs/sample-cloud/overleaf.zip"):
        z = zipfile.ZipFile(io.BytesIO(client.get(url).content))
        names = z.namelist()
        assert {"main.tex", "references.bib"} <= set(names) and "main.pdf" not in names
        tex = z.read("main.tex").decode()
        for pic in set(pj.re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]*)\}", tex)):
            assert pic in names
    r = client.post("/api/projects/import", content=client.get(f"/api/projects/{paper}/overleaf.zip").content)
    assert r.status_code == 200 and r.json()["title"] == client.get(f"/api/projects/{paper}").json()["title"]
    assert client.post("/api/projects/import", content=b"not a zip").status_code == 400


def test_zip_cannot_write_outside(client, tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("main.tex", "\\documentclass{article}")
        z.writestr("../../evil.tex", "x")
        z.writestr("run.bat", "x")
    pid = client.post("/api/projects/import", content=buf.getvalue()).json()["id"]
    assert [f["name"] for f in client.get(f"/api/projects/{pid}").json()["files"]] == ["main.tex"]
    assert not list(tmp_path.rglob("evil.tex"))


@pytest.mark.parametrize("fid", list(formats.FORMATS))
def test_change_format_keeps_the_text(client, paper, fid):
    before = client.get(f"/api/projects/{paper}/files/main.tex").text
    r = client.post(f"/api/projects/{paper}/format", json={"format": fid})
    assert r.status_code == 200, r.text
    tex = client.get(f"/api/projects/{paper}/files/main.tex").text
    assert tex.count("\\section{") == before.count("\\section{") and "<<" not in tex
    assert pj.latex_title(tex) == pj.latex_title(before)
    if not formats.get(fid).natbib:
        assert "\\citep" not in tex and "\\citet" not in tex
    assert {f["name"] for f in client.get(f"/api/projects/{paper}").json()["files"]} >= {
        p.name for p in formats.get(fid).folder.iterdir() if p.name != "template.tex"}


def test_paste_a_reference_from_google_scholar(client, paper):
    bib = "@article{vaswani2017attention,\n  title={Attention is all you need},\n  author={Vaswani, Ashish},\n  year={2017}\n}"
    r = client.post(f"/api/projects/{paper}/cite", json={"bibtex": bib}).json()
    assert r["keys"] == ["vaswani2017attention"] and r["added"]
    assert not client.post(f"/api/projects/{paper}/cite", json={"bibtex": bib}).json()["added"]  # not twice
    assert "Attention is all you need" in client.get(f"/api/projects/{paper}/files/references.bib").text
    assert client.post(f"/api/projects/{paper}/cite", json={"bibtex": "hello"}).status_code == 400


def test_editing_code(client, paper, monkeypatch):
    monkeypatch.setenv("EDIT_CODE", "open-sesame")
    new = {"title": "Mine", "format": "plain"}
    assert client.post("/api/projects", json=new).status_code == 401
    assert client.post("/api/projects", json=new, headers={"X-Edit-Code": "open-sesame"}).status_code == 200
    assert client.post(f"/api/projects/{paper}/versions", json={}).status_code == 200  # who may edit a paper needs no code


def test_errors_have_line_numbers():
    e = pj.parse_errors("error: main.tex:12: Undefined control sequence\nerror: halted on potentially-recoverable error")
    assert e == [{"file": "main.tex", "line": 12, "message": "Undefined control sequence"}]
    e = pj.parse_errors("! Undefined control sequence.\nl.40 \\foo\n         bar")
    assert e[0]["line"] == 40


def _pdf_word(pid, word, nth=0):
    """Page and middle of a word in the PDF, as parts of the page."""
    import pymupdf
    found = []
    with pymupdf.open(collab._project(pid).pdf()) as doc:
        for n, page in enumerate(doc):
            for x0, y0, x1, y1, w, *_ in page.get_text("words"):
                if w.strip(".,()") == word:
                    found.append({"page": n + 1, "x": (x0 + x1) / 2 / page.rect.width, "y": (y0 + y1) / 2 / page.rect.height})
    return found[nth]


def test_a_click_in_the_pdf_finds_the_exact_word_and_back(client, paper):
    lines = client.get(f"/api/projects/{paper}/files/main.tex").text.split("\n")
    for nth in range(4):  # the same word at different places must not be mixed up
        spot = _pdf_word(paper, "adapter", nth)
        at = client.post(f"/api/projects/{paper}/locate", json=spot).json()
        assert lines[at["line"] - 1][at["column"]:at["column"] + at["length"]] == "adapter", at
        back = client.post(f"/api/projects/{paper}/show", json={k: at[k] for k in ("file", "line", "column")}).json()
        x0, y0, x1, y1 = back["boxes"][0]
        assert back["exact"] and back["page"] == spot["page"] and x0 < spot["x"] < x1 and y0 < spot["y"] < y1


def test_the_two_way_link_follows_changed_text(client, paper):
    spot = _pdf_word(paper, "adapter", 1)
    old = client.post(f"/api/projects/{paper}/locate", json=spot).json()
    text = client.get(f"/api/projects/{paper}/files/main.tex").text
    r = client.put(f"/api/projects/{paper}/files/main.tex", content=("% one\n% two\n" + text).encode())
    assert r.status_code == 200
    new = client.post(f"/api/projects/{paper}/locate", json=spot).json()
    assert (new["line"], new["column"]) == (old["line"] + 2, old["column"])
    assert client.post(f"/api/projects/{paper}/show", json={"file": "none.tex", "line": 1}).json() == {"page": None}


def test_the_word_link_is_good_on_whole_papers():
    from pathlib import Path

    import pymupdf

    from server import sync
    run = Path(__file__).parent.parent / "examples" / "sample_run"
    files = {name: (run / f).read_text(encoding="utf-8")
             for name, f in (("main.tex", "paper_final.tex"), ("references.bib", "references.bib"))}
    with pymupdf.open(run / "paper_final.pdf") as doc:
        m = sync.Map(doc, files)
    right = 0
    for word, page, boxes in m.pdf:
        b = boxes[0]
        at = m.to_text(page, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        line = files[at["file"]].split("\n")[at["line"] - 1]
        right += sync.norm(line[at["column"]:at["column"] + at["length"]]) == word
    assert right / len(m.pdf) > 0.9


def test_share_tells_the_network_address_only_to_this_computer(client, monkeypatch):
    monkeypatch.setenv("EDIT_CODE", "abc")
    assert client.get("/api/share").json() == {"needs_code": True, "network": None}
