"""The slip experiment: its tables, its scoring and its statistics are checked before any model is asked."""
from research import slips


def latex(t, task="copy", change=None):
    rows, cols = slips.target(t, task)
    cell = {(r, c): t["cells"][i][j] for i, r in enumerate(t["rows"]) for j, c in enumerate(t["cols"])}
    grid = [[cell[(c, r) if task == "turned" else (r, c)] for c in cols] for r in rows]
    for (i, j), v in (change or {}).items():
        grid[i][j] = v
    return "\\begin{tabular}{l} Method & " + " & ".join(cols) + " \\\\ \\hline\n" + "\n".join(
        f"{r} & " + " & ".join(g) + r" \\" for r, g in zip(rows, grid, strict=True)) + "\n\\end{tabular}"


def test_a_right_answer_has_no_wrong_cell_in_any_task():
    for seed in range(20):
        t = slips.make(seed)
        assert len({v for r in t["cells"] for v in r}) == slips.ROWS * slips.COLS
        for task in slips.TASKS:
            res = slips.score(t, task, latex(t, task))
            assert res["usable"] and set("".join(res["marks"])) == {"."}


def test_each_kind_of_wrong_cell_is_named():
    t = slips.make(3)
    c = t["cells"]
    res = slips.score(t, "copy", latex(t, change={(0, 1): c[2][1], (1, 1): c[1][5], (2, 1): c[4][6], (3, 1): "1.5", (4, 1): ""}))
    assert [m[1] for m in res["marks"]] == ["R", "C", "O", "X", "-", ".", ".", "."] and res["origin"][0][1] == 2
    assert not slips.score(t, "copy", "I cannot do that")["usable"]


def test_pairs_differ_only_in_the_shared_cells():
    t = slips.make(5)
    for k in slips.SHARED:
        s = slips.share(t, k)
        changed = [(i, j) for i in range(slips.ROWS) for j in range(slips.COLS) if s["cells"][i][j] != t["cells"][i][j]]
        assert changed == [(t["a"], j) for j in range(slips.END - k + 1, slips.END + 1)]
        nxt = slips.END + 1
        good, bad = latex(s), latex(s, change={(t["a"], nxt): s["cells"][t["b"]][nxt]})
        assert not slips.slipped(s, slips.score(s, "copy", good)) and slips.slipped(s, slips.score(s, "copy", bad))


def test_statistics():
    assert abs(slips.mcnemar(8, 1) - 0.0390625) < 1e-9 and slips.mcnemar(0, 0) == 1
    lo, hi = slips.wilson(5, 10)
    assert abs(lo - 0.2366) < 1e-3 and abs(hi - 0.7634) < 1e-3
    run = [[[None, 3, 3, 3, 3, None, None, None, None]] for _ in range(6)]
    spread = [[[1, None, 3, None, 5, None, 6, None, 1]] for _ in range(6)]
    assert slips.goes_on(run)["p"] < 0.01 and slips.goes_on(spread)["p"] > 0.5


def test_next_number_tables_differ_only_where_they_should():
    from research import nextnumber as nn
    for seed in range(15):
        t = nn.table(seed)
        a, b, nxt = t["a"], t["b"], slips.END + 1
        assert t["cells"][a][nxt][0] != t["cells"][b][nxt][0]
        for c in nn.CONDITIONS:
            s = nn.condition(t, c)
            changed = [(i, j) for i in range(slips.ROWS) for j in range(slips.COLS) if s["cells"][i][j] != t["cells"][i][j]]
            n = 3 if c == "mixed" else int(c)
            assert changed == [(a, j) for j in range(slips.END - n + 1, slips.END + 1)]
            agree = [j for j in range(slips.END + 1) if s["cells"][a][j] == s["cells"][b][j]]
            assert agree == ([slips.END] if c == "mixed" else [j for _, j in changed])
            assert latex(s).replace(" \\hline\n", "").count(nn.beginning(s).split("\n")[-1]) == 1
            assert s["cells"][a][nxt] not in nn.beginning(s).split("\n")[-1]


def test_numbers_that_stay_in_their_old_place_are_recognised():
    t = slips.make(11, 8, 8)
    for task in slips.TASKS[1:]:
        rows, cols = slips.target(t, task)
        old = [t["cells"][t["rows"].index(r)] for r in rows] if task == "columns" else t["cells"]
        answer = "\n".join(f"{r} & " + " & ".join(old[i]) + r" \\\\" for i, r in enumerate(rows))
        res = slips.stayed(t, task, answer, 200)
        assert res["wrong"] > 20 and res["stayed"] == res["wrong"] and res["chance"] < 0.35 * res["wrong"], task
        assert slips.stayed(t, task, latex(t, task))["wrong"] == 0


def test_extra_column_changes_only_its_place():
    t = slips.make(5000, 12, 12)
    apart, last = (slips.prompt(t, "columns", c) for c in ("apart", "last"))
    assert sorted(apart.split()) == sorted(last.split()) and apart != last
    assert "Net | ok | " in apart and "Net | ok | " not in last
    assert len(slips.moved_first(40)) == 40
    want = [t["cols"].index(c) for c in slips.target(t, "columns")[1]]
    assert slips.wrong_columns(t, latex(t, "columns")) == want


def test_the_main_test_uses_new_tables_and_a_number_that_is_nowhere_else():
    used = {t: {s + 1000 * t for s in slips.moved_first(100, t)} for t in (5, 6, 7)}
    assert not (used[5] & used[6] or used[5] & used[7] or used[6] & used[7]) and len(used[7]) == 100
    assert len(list(slips.jobs(7, 100))) == 300 and len(list(slips.jobs(6, 12))) == 12
    t = slips.make(7001, 12, 12)
    left_out = slips.extra(t)
    assert len(set(left_out)) == 12 and not set(left_out) & {v for r in t["cells"] for v in r}
    text = slips.prompt(t, "columns", "number")
    assert all(f"| {n} | {v} | {r[0]} |" in text for n, v, r in zip(t["rows"], left_out, t["cells"], strict=True))
    assert "Leave out the column Check" in text


def test_a_pulled_first_column_is_traced_to_its_place(tmp_path, monkeypatch):
    import json
    rows = []
    for s in slips.moved_first(100, 7):
        t = slips.make(s + 7000, 12, 12)
        order = [t["rows"].index(r) for r in slips.target(t, "columns")[0]]
        first = {(i, 0): t["cells"][o][0] for i, o in enumerate(order)}
        number = {(i, 0): slips.extra(t)[o] for i, o in enumerate(order)}
        for way, change in (("last", first if s % 2 else None), ("apart", None), ("number", number)):
            a = latex(t, "columns", change)
            rows.append({"test": 7, "seed": s, "check": way, "model": "m", "answer": a, **slips.score(t, "columns", a)})
    x = slips.first_columns(rows, 7)
    odd = sum(s % 2 for s in x)
    assert {v["number"]["holds"] for v in x.values()} == {12}
    assert not any(v["apart"]["first"] or v["last"]["other"] for v in x.values())
    c = slips.compare(x, "last", "first")
    assert (c["pairs"], c["more"], c["less"]) == (100, odd, 0) and all(v["last"]["holds"] == 0 for s, v in x.items() if s % 2)
    monkeypatch.setattr(slips, "OUT", tmp_path)
    (tmp_path / "m.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    assert f"First column of the source {odd}," in slips.main_test()
    (tmp_path / "m.jsonl").write_text("\n".join(map(json.dumps, rows[:-1])), encoding="utf-8")
    assert "not compared yet" in slips.main_test() and "Only this way" not in slips.main_test()


def test_holm():
    assert [round(p, 3) for p in slips.holm([0.01, 0.04, 0.03])] == [0.03, 0.06, 0.06]


def test_tables_for_the_look_inside():
    from research import inside
    seeds = [*inside.CHOOSE, *inside.MAIN, *inside.FIND]
    assert len(set(seeds)) == 170
    for seed in seeds[::8]:
        t = inside.table(seed)
        right, pulled = inside.numbers(t)
        assert right[0] != pulled[0] and latex(t, "columns").split("\n")[1].startswith(f"{t['rows'][0]} & {right} &")
        assert inside.beginning(t).endswith(f"{t['rows'][0]} & ") and right not in inside.beginning(t)
        for way in ("last", "apart", "number"):
            text = slips.prompt(t, "columns", way) + inside.beginning(t)
            for number in (right, pulled):
                assert text[inside.place(text, t, number):].startswith(number + " |")
        assert (f"| {t['rows'][0]} | {pulled} |" in slips.prompt(t, "columns", "last"))


def test_control_heads_are_in_the_same_layers_and_were_not_found():
    from research import inside
    found = [(3, 1), (3, 2), (7, 0)]
    for draw in range(5):
        c = inside.others(found, 12, draw)
        assert sorted(a for a, _ in c) == [3, 3, 7] and not set(c) & set(found)
