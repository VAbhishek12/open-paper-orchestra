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
