# Results so far

First results, 30 December 2026. **One model has finished test 4** (Nemotron 3.5 Lightning, 30B, thinking switched off, temperature 0,
120 tables, of which 3 are counted as unfinished). Two more models have only a few tables. Read these as a first signal.

| Task | Tables | All cells right | Wrong cells | At the old position | Expected by chance |
|---|---|---|---|---|---|
| New row order | 40 | 40 | 0 | 0 | 0 |
| New column order | 38 | 22 | 253 | 156 (62%) | 1.6 |
| Turned table | 39 | 30 | 39 | 36 (92%) | 0.4 |

- **H3 (the task matters): fits.** A new row order was never a problem. A new column order went wrong in 16 of 38 tables.
- **H4 (labels move, numbers stay): fits only in part, and the first reading was too simple.** Looking at whole columns shows it.
  The model does not leave all numbers in place. It gets **one or a few whole columns** wrong, the same in every row. Of 20 wrong
  columns in 12 tables, 8 are the first column that is written, and in all 8 it holds the numbers of the **first column of the
  source**. The other 12 are a mix: 4 hold the numbers of the same place in the source, 3 those of a neighbour column.
  In turned tables 32 of 39 wrong cells are in the first row that is written.
- **The largest model does not show it.** GPT-OSS 120B was right in 33 of 35 tables. In one table it mixed up three neighbour
  columns (38 cells), and none of those cells was at the old position. Qwen3.8 27B was right in all 9 tables that it finished.
- **H5 (it breaks suddenly): does not fit.** No table was almost all wrong, and the turned tables did not get worse with size. The two
  broken 14 by 12 tables from the first look were not seen again in square tables. Tables that are not square need their own test.
- **H2 (a shared value starts a slip): no sign of it** in 6 tables with one very small model. Too few to decide.

Still open: wrong cells in one table belong together, so the final test must count tables and not cells. More models are needed.

## The new guess (written after seeing these results, so it needs new tables)

- **H6, the start of a row pulls.** In the source, the first number always comes right after the row name. When the model writes a
  row name, it tends to go on with what came after that name before. This is what an induction head does.
  Prediction 1: when the column that must be written first is not the first one of the source, mistakes gather in the first written
  column. Prediction 2: they get rarer when the row name is not followed by the first number in the source, for example when a
  running number or the group name stands between them.

### Test 5, first 40 tables (Nemotron 3.5 Lightning, 38 usable pairs)

| Wrong in this table | Name next to the first number | Another column between them | Only the first way | Only the second way | p |
|---|---|---|---|---|---|
| First written column | 10 | 2 | 9 | 1 | 0.02 |
| Any other column | 20 | 19 | 8 | 7 | 1.0 |

This is what H6 predicted: a column between the name and the numbers removes most mistakes in the first written column, and changes
nothing in the others. In 7 of the 10 tables the first written column held the first column of the source. So H6 explains one part
of the mistakes. Most tables also had mistakes in later columns, and those have another cause that is not known yet.

### Test 5, repeat with 60 new tables (same model, 57 usable pairs)

| Wrong in this table | Name next to the first number | Another column between them | Only the first way | Only the second way | p |
|---|---|---|---|---|---|
| First written column | 16 | 8 | 11 | 3 | 0.057 |
| Any other column | 29 | 20 | 17 | 8 | 0.11 |

**The repeat is weaker than the first run.** The direction is the same and the mistakes in the first column halve, but p is just above
0.05. The other columns also got somewhat better this time, so it is less clear that the effect belongs to the first column only.
In 13 of the 16 tables the first written column held the first column of the source, which fits H6.
Fair summary for now: likely a real effect in this model, smaller than the first run made it look. It is not settled. Needed next:
more tables with the number fixed beforehand, other models, and a look inside a small model.
