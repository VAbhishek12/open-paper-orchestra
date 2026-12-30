"""Who may open, edit and share a paper. Every rule is tested on the server, without the buttons of the page."""
import json
import time

import pytest

from server import access, collab
from tests.test_collab import GUEST, STRANGER, Person, client, paper  # noqa: F401

AS_GUEST, AS_STRANGER = {"X-Person": GUEST}, {"X-Person": STRANGER}


@pytest.fixture()
def link(client, paper):  # noqa: F811
    return client.get(f"/api/projects/{paper}/people").json()["link"]


def join(client, paper, link, who=AS_GUEST, name="Asha"):  # noqa: F811
    return client.post(f"/api/projects/{paper}/enter", json={"link": link, "name": name}, headers=who).json()["me"]


def test_only_invited_people_come_in(client, paper, link):  # noqa: F811
    base = f"/api/projects/{paper}"
    for path in ("", "/people", "/files/main.tex", "/paper.pdf", "/pages/1.png", "/overleaf.zip", "/versions"):
        assert client.get(base + path, headers=AS_GUEST).status_code == 403, path
    assert join(client, paper, "wrong-link") is None
    assert client.get("/api/projects", headers=AS_GUEST).json() == []
    me = join(client, paper, link)
    assert me["name"] == "Asha" and not (me["owner"] or me["edit"] or me["share"])
    for path in ("", "/people", "/files/main.tex", "/paper.pdf", "/pages/1.png", "/overleaf.zip", "/versions"):
        assert client.get(base + path, headers=AS_GUEST).status_code == 200, path
    assert [p["edit"] for p in client.get("/api/projects", headers=AS_GUEST).json()] == [False]


CHANGES = [("PUT", "/files/new.tex"), ("DELETE", "/files/references.bib"), ("POST", "/build"), ("POST", "/versions"),
           ("POST", "/versions/x/restore"), ("POST", "/agent"), ("POST", "/suggestions/all/accept"), ("POST", "/format"),
           ("POST", "/cite")]


def test_a_reader_cannot_change_anything(client, paper, link):  # noqa: F811
    join(client, paper, link)
    for method, path in CHANGES:
        body = {"format": "ieee"} if path == "/format" else {}
        r = client.request(method, f"/api/projects/{paper}{path}", json=body, headers=AS_GUEST)
        assert r.status_code == 403, path


def test_no_way_to_change_a_paper_was_forgotten(client, paper, link):  # noqa: F811
    """Every address that belongs to one paper refuses a stranger, also ones that are added later."""
    seen = 0
    for route in collab.router.routes:
        if "{pid}" not in route.path or not getattr(route, "methods", None) or route.path.endswith("/enter"):
            continue
        url = route.path.replace("{pid}", paper).replace("{path:path}", "main.tex").replace("{page}", "1")
        url = url.replace("{vid}", "x").replace("{sid}", "all").replace("{action}", "accept").replace("{person}", "x")
        for method in route.methods - {"HEAD"}:
            body = {"page": 1, "x": 0.5, "y": 0.5, "file": "main.tex", "line": 1, "format": "ieee"}
            assert client.request(method, url, json=body, headers=AS_STRANGER).status_code == 403, (method, url)
            seen += 1
    assert seen > 18


def test_the_owner_decides_who_edits_and_shares(client, paper, link):  # noqa: F811
    me, base = join(client, paper, link), f"/api/projects/{paper}"
    assert client.get(base + "/people", headers=AS_GUEST).json()["link"] is None
    assert client.post(f"{base}/people/{me['id']}", json={"edit": True}, headers=AS_GUEST).status_code == 403
    assert client.post(f"{base}/people/{me['id']}", json={"edit": True}).json()["edit"]
    assert client.post(base + "/versions", json={"label": "Mine"}, headers=AS_GUEST).status_code == 200
    assert client.get(base + "/people", headers=AS_GUEST).json()["link"] is None  # editing does not include sharing
    client.post(f"{base}/people/{me['id']}", json={"share": True})
    assert client.get(base + "/people", headers=AS_GUEST).json()["link"] == link
    for url in ("/link", f"/people/{me['id']}"):  # only the owner gives rights and makes links
        assert client.post(base + url, json={}, headers=AS_GUEST).status_code == 403
    client.post(f"{base}/people/{me['id']}", json={"edit": False})
    assert client.post(base + "/versions", json={}, headers=AS_GUEST).status_code == 403


def test_a_removed_person_cannot_come_back_with_the_old_link(client, paper, link):  # noqa: F811
    me, base = join(client, paper, link), f"/api/projects/{paper}"
    ticket = client.get(base, headers=AS_GUEST).json()["ticket"]
    assert client.get(f"{base}/pages/1.png?k={ticket}", headers=AS_STRANGER).status_code == 200
    assert client.delete(f"{base}/people/{me['id']}").status_code == 200
    assert client.get(base, headers=AS_GUEST).status_code == 403
    assert client.get(f"{base}/pages/1.png?k={ticket}", headers=AS_STRANGER).status_code == 403
    assert join(client, paper, link) is None
    assert join(client, paper, client.get(base + "/people").json()["link"])


def test_a_new_link_stops_the_old_one(client, paper, link):  # noqa: F811
    join(client, paper, link)
    new = client.post(f"/api/projects/{paper}/link").json()["link"]
    assert new != link and join(client, paper, link, AS_STRANGER) is None and join(client, paper, new, AS_STRANGER)
    assert client.get(f"/api/projects/{paper}", headers=AS_GUEST).status_code == 200  # who is in stays in


def test_a_ticket_only_reads(client, paper):  # noqa: F811
    base = f"/api/projects/{paper}"
    ticket = client.get(base).json()["ticket"]
    assert client.post(f"{base}/versions?k={ticket}", json={}, headers=AS_STRANGER).status_code == 403
    a = access.of(collab._project(paper).dir)
    who = ticket.split(".")[0]
    assert a.from_ticket(ticket) == who and a.from_ticket(ticket[:-1] + ("0" if ticket[-1] != "0" else "1")) is None
    old = f"{who}.{int(time.time()) - 5}"
    assert a.from_ticket(f"{old}.{a._sign(old)}") is None


def test_keys_are_not_stored_or_shown(client, paper, link):  # noqa: F811
    join(client, paper, link)
    saved = (collab._project(paper).dir / "access.json").read_text(encoding="utf-8")
    shown = client.get(f"/api/projects/{paper}/people", headers=AS_GUEST).text
    assert GUEST not in saved + shown and access._hash(GUEST) in saved and access._hash(GUEST) not in shown


def test_each_owner_gets_an_own_copy_of_a_finished_paper(client, paper):  # noqa: F811
    again = client.post("/api/projects", json={"run": "sample-cloud"}).json()["id"]
    other = client.post("/api/projects", json={"run": "sample-cloud"}, headers=AS_STRANGER).json()["id"]
    assert again == paper and other != paper
    assert client.get(f"/api/projects/{paper}", headers=AS_STRANGER).status_code == 403


def test_a_paper_without_an_owner_waits_for_somebody_at_the_server(client, paper):  # noqa: F811
    folder = collab._project(paper).dir
    (folder / "access.json").unlink()
    access._cache.clear()
    collab._rooms.clear()
    r = client.post(f"/api/projects/{paper}/enter", json={}, headers=AS_STRANGER).json()
    assert r == {"me": None, "can_take_over": False}


def test_reader_sees_typing_but_cannot_type(client, paper, link):  # noqa: F811
    me = join(client, paper, link)
    url = f"/api/projects/{paper}/live"
    with client.websocket_connect(url) as a, client.websocket_connect(url) as b:
        ann, bob = Person(a, "Ann"), Person(b, "Asha", GUEST)
        bob.type("\\begin{abstract}\n", "A reader writes this. ")
        ann.type("\\begin{abstract}\n", "The owner writes this. ")
        while "The owner writes this." not in bob.text():
            bob.read()
        assert "A reader writes this." not in client.get(f"/api/projects/{paper}/files/main.tex").text
        client.post(f"/api/projects/{paper}/people/{me['id']}", json={"edit": True})
        bob.until("access")
    with client.websocket_connect(url) as a, client.websocket_connect(url) as b:  # the page connects again with a clean copy
        ann, bob = Person(a, "Ann"), Person(b, "Asha", GUEST)
        assert "A reader writes this." not in bob.text()
        bob.type("\\section{Introduction}\n", "Now I may write. ")
        while "Now I may write." not in ann.text():
            ann.read()


def test_removing_closes_the_live_connection(client, paper, link):  # noqa: F811
    me = join(client, paper, link)
    with client.websocket_connect(f"/api/projects/{paper}/live") as b:
        bob = Person(b, "Asha", GUEST)
        client.delete(f"/api/projects/{paper}/people/{me['id']}")
        bob.until("removed")
    with client.websocket_connect(f"/api/projects/{paper}/live") as b:
        b.send_text(json.dumps({"type": "hello", "person": STRANGER}))
        assert json.loads(b.receive_text())["type"] == "removed"


def test_asking_to_edit(client, paper, link):  # noqa: F811
    me, base = join(client, paper, link), f"/api/projects/{paper}"
    client.post(base + "/ask-to-edit", headers=AS_GUEST)
    asks = lambda: next(p for p in client.get(base + "/people").json()["people"] if p["id"] == me["id"])["asks"]  # noqa: E731
    assert asks()
    client.post(f"{base}/people/{me['id']}", json={"edit": True})
    assert not asks()
