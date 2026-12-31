# Results so far

## Main test (test 7), 30 December 2026: two of three models are finished

The plan fixed the guesses, the 100 tables per model and the rules before the first answer. GPT-OSS 20B is still running.

| Model | Number after the name is... | Tables | First column wrong | Wrong in *apart* | p | p for four comparisons (Holm) |
|---|---|---|---|---|---|---|
| Nemotron 3.5 Lightning 30B | the first number (*last*) | 95 | 34 | 19 | 0.011 | 0.023 |
| Nemotron 3.5 Lightning 30B | a number to leave out (*number*) | 97 | 31 | 19 | 0.0075 | 0.023 |
| Nemotron 3 Nano Omni 30B | the first number (*last*) | 94 | 57 | 46 | 0.071 | 0.071 |
| Nemotron 3 Nano Omni 30B | a number to leave out (*number*) | 99 | 75 | 49 | 0.000006 | 0.000025 |

In *apart* the word "ok" stands between the row name and the first number. The final correction will be over six comparisons. Whatever
the third model shows, the three small p-values stay below 0.05.

What the wrong first column holds:

| Model | Way | Wrong | First column of the source | Column to leave out | Another column | Mixed |
|---|---|---|---|---|---|---|
| Lightning | *last* | 34 | **31** | 0 | 2 | 1 |
| Lightning | *number* | 31 | 14 | 9 | 8 | 0 |
| Nano Omni | *last* | 57 | **51** | 0 | 5 | 1 |
| Nano Omni | *number* | 75 | 8 | **63** | 1 | 3 |

- **Supported: a wrong first column is not random.** In *last* it holds the first column of the source in 82 of 91 cases.
- **Supported in Nano Omni: the number after the name is pulled in, even when it must be left out** (63 of 75). In Lightning only 9 of 31.
- **Supported in one model only: a word in between helps (H6).** Clear in Lightning, too weak in Nano Omni.
- **Against the simple explanation:** in Lightning the *other* columns changed about as much (55 tables wrong against 39). The plan
  said that this counts against H6. So the extra column also makes the whole task easier or harder, not only its beginning.
  In Nano Omni the other columns went the opposite way (76 against 85).
- **It is not the whole story.** Also with the word in between, the first column was wrong in 19 to 49 tables.
- Of the eight models that were asked, three passed the rule for the main test. Qwen4 35B, Inkling 2 Mini, Inkling 2 Small and
  Laguna XS 2.1 never got the first column wrong in 11 or 12 finished tables. ALLaM 2 7B gave no finished answer, so nothing can be said about it.

**What comes next:** GPT-OSS 20B.

## Test 8, 30 December 2026: looking inside Qwen2.5 7B

Qwen2.5 7B passed the rule: right in 16 of 20 tables, first source number in 2 of 20. *Gap* is how much more likely the right number is
than the first number of the source row (difference of log-probabilities).

**Step 1, not supported.** The gap is not clearly smaller when the number stands next to the row name.

| Way | Right number written | First source number written | Column to leave out written | Mean gap |
|---|---|---|---|---|
| *last* | 94 of 100 | 2 | 0 | 8.95 |
| *apart* | 95 of 100 | 1 | 0 | 9.28 |
| *number* | 86 of 100 | 4 | 4 | 8.44 |

*last* minus *apart*: -0.33 (95% interval -0.85 to +0.21).

**Step 3, the main comparison, supported.** Ten heads that look at the first source number were blocked from looking there.

| Change when the look is blocked | The 10 found heads | 10 random heads of the same layers | Found minus random |
|---|---|---|---|
| Gap | +1.07 (+0.86 to +1.28) | +0.01 (-0.06 to +0.08) | **+1.06 (+0.86 to +1.26)** |
| Right number | +0.01 (-0.00 to +0.01) | +0.01 (+0.00 to +0.02) | -0.00 (-0.01 to +0.01) |
| Wrong first source number | -1.06 (-1.27 to -0.86) | -0.00 (-0.07 to +0.07) | -1.06 (-1.27 to -0.87) |

- **These heads make the wrong number more likely.** Without their look it is about a third as likely (e to the power -1.06 is 0.35).
  The right number stays as likely as before.
- **Five of the ten are among the ten strongest induction heads**, heads that look at what came after the same word the first time. The
  one that looks most (layer 14, head 0: 0.44 of its attention) is one of them.
- **It did not change the answers here:** 94 tables were right before and 94 after. The model is right so often that there was little to repair,
  and the effect of 1.06 is small next to the gap of about 9.
- **Fair summary:** the plan needed both steps for full support, and step 1 failed. So the heads carry a pull towards the first source
  number, but this test does not show that they cause the mistakes, or that the word in between weakens the pull. It is one model.

**Test 8, first try (30 December 2026, Kaggle, 2 x T4).** The two smaller models do not make the mistake, so they cannot show where it
comes from: Qwen2.5 1.5B wrote the right first number in 20 of 20 tables, Qwen2.5 3B in 19 of 20, and neither ever wrote the first
source number. The third, Qwen2.5 7B, stopped because the GPU memory was full. The program now clears the memory between two models.
The tables and the rule for choosing a model are unchanged. If 7B does not make the mistake either, that is the result.

## Earlier tests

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
