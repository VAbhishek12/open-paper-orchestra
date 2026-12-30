# Why does a language model put a real number in the wrong row?

Plan written on 30 December 2026, before any result was seen. Later changes are added at the end with a date.

## Where the question comes from
A paper writer built in this repository (Open PaperOrchestra) copied a results table from an experiment log. All numbers in
its table were real, but 20 cells held the value of another method. Seven cells in a row had slipped to the same wrong row,
while the first and the last column were right.

## What is known
- About four in five unsupported numbers in papers written by AI agents are real values from the wrong experiment, metric or
  run (Alfaqeeh et al., arXiv 2610.38691). That study labels finished papers. It does not test what causes the errors.
- Models of all sizes misquote table values while they reason (Yang et al., ACL 2026, arXiv 2606.32029). The authors write
  that they did not study the causes.
- Long lists of numbers are not copied perfectly (Haque et al., arXiv 2601.03640).
- Small models lose track of which value belongs to which name as the number of pairs grows (Ravulapalli and Chadha,
  arXiv 2609.30634), and the right pair can often still be read from the hidden state (arXiv 2609.11216).
- Turning a table gets harder for GPT-3.5 as the table grows (Liu et al., arXiv 2312.16702), and models handle shuffled columns
  worse than shuffled rows when they answer questions (arXiv 2404.18585). Neither describes what the wrong tables look like.
- Induction heads copy what followed an earlier occurrence of the current token (Olsson et al., arXiv 2209.11895).

What we did not find: a controlled test of what starts such a slip while a table is written, and of whether it goes on.

## Guesses to test
- **H1, slips go on.** Wrong cells are not spread at random. After one cell from a wrong row, the next cell comes from the
  same wrong row more often than chance.
- **H2, a shared value starts a slip.** If row A has the same value as row B in one column, the next cell of row A is taken from
  row B more often than in the same table without the shared value. A copying mechanism that looks for "what came after
  this number" predicts this. The effect should grow with the number of shared values in a row.
- **H3, the task matters.** Changing the order of columns or turning the table makes more errors than plain copying.

What would prove us wrong: for H2, no difference between the pairs. For H1, runs of wrong cells no longer than in shuffled data.

## Method
Tables are made by code, with made-up method and benchmark names and random values with one decimal, so a model cannot know
them. The model gets the table in Markdown and writes it in LaTeX. Plain code compares every cell with the source. No model judges.
- **Test 1 (H1, H3):** four tasks (copy, new row order, new column order, turned table).
- **Test 2 (H2):** pairs of tables that differ in 0, 1, 2 or 3 shared values between two rows. Everything else is the same.
- A wrong cell is: from another row, from another column, from elsewhere in the table, not in the table at all, or missing.
- **Statistics:** exact McNemar test for pairs, 95% Wilson intervals for rates, a permutation test for H1. Test 2 has one main
  comparison per model (0 against 3 shared values). With several models, the Holm correction is used.
- Tables where the model gives no usable table are counted and reported, not dropped in silence.

## After this
If H2 holds: look inside a small open model (attention and patching) for the copying heads, and test simple cures, such as
writing the row name next to every value, or letting code fill the table.

## Changes
**30 December 2026, after a first small run of test 2 and before test 3 was run.** Nemotron 3.5 Lightning (30B) copied 26
tables (1,872 cells) without a mistake, so test 2 cannot show an effect there. Qwen2.5 0.5B made many mistakes but turned the
table by itself, which test 2 counts as unusable. Test 3 is added and is now the main test of H2:

- **Test 3 (H2, next number).** The model gets the table, and also the start of a correct answer, up to the cell after the
  shared values. It writes only the next number. Conditions: 0, 1, 2 or 3 shared values with one other row, and as a control 3
  shared values that come from three different rows. The control has just as many repeated numbers, but they do not agree on one row.
- **Main measure:** the number written is the one of the other row (yes or no), 0 against 3 shared, paired by table.
- **Second measure:** the log-probability of the first digit of the right number minus that of the other row's number.
  Tables are built so that these two digits differ.
- **H2 predicts:** more slips and a smaller gap with 1, 2 and 3 shared values. If several values must agree before the model
  slips, the control is close to 1 shared value and not to 3.

**30 December 2026, after a small run to find a task that causes mistakes, and before test 4 was run.** What was seen:
Nemotron 3.5 Lightning was right on all 8 by 9 tables. With 14 by 12 it got 1 and 12 of 168 cells right when it had to turn the
table (two tables), and it mixed up two or fewer columns in every row when it had to change the column order. In the turned
tables the row and column names were right, but the numbers stood where they stood in the source. The first look at test 3
(6 tables, Qwen2.5 0.5B) showed no slip at all and a small loss of certainty, so H2 looks weak for plain copying. The 6 and the
2 tables are not used in the tests below.

- **H4, labels move and numbers stay.** When the order must change, the model writes the new names but copies the numbers in the
  old order. Prediction: a wrong cell holds the number that stands at the same position in the source far more often than chance.
- **H5, it breaks suddenly.** Tables are either almost all right or almost all wrong, and the share of broken tables grows
  steeply with the size. Prediction: few tables have between 20% and 80% right cells.
- **Test 4.** Square tables of 8, 10, 12 and 14 rows; new row order, new column order, turned; 10 tables each. Chance for H4 is
  measured by comparing with the same positions of the source after its rows and columns are shuffled (1,000 times).
- What would prove us wrong: wrong cells spread over the table with no link to the old position, or many half-right tables.

**30 December 2026, while test 4 was running.** An answer with more than 20% missing cells is counted as unfinished and not as
broken, because it says nothing about where numbers go. The first look (two tables of 14 by 12) was not square and test 4 is. If square
tables turn out fine, a test 5 with tables that are not square follows, planned here first.

**30 December 2026, after test 4 and before test 5.** Test 4 showed that whole columns go wrong, most often the first one that is
written, and that it then holds the first column of the source.

- **H6, the start of a row pulls.** A row name in the source is followed by the first number, and the model goes on the same way.
- **Test 5.** 12 by 12 tables, new column order, 40 new tables. The source has one more column, "Check", with the word "ok" in every
  row, and the model is told to leave it out. Each table is asked in two ways that differ only in the place of this column:
  *last*, where it is at the end, so the name is followed by the first number, and *apart*, where it stands between them.
- **Main measure:** is the first written column wrong (more than half of its cells), yes or no, per table. Test: exact McNemar on the pairs.
- **Second measure:** the same for all other columns together. If they change as much as the first column, H6 is wrong,
  because then the extra column made the whole task different.
- The first column to be written is never the first one of the source, in both ways.

**30 December 2026, after test 5 and before its repeat.** Test 5 agreed with H6 (p = 0.02, 38 pairs, one model). One result of this
strength can be luck. So the same test is repeated once with the same model on the next 60 tables, with the same measures. The two
parts are reported apart, and the repeat counts whatever it shows. After that the test goes to other models.

**30 December 2026, before tests 6 and 7 were run.** Test 5 and its repeat used one model, and the repeat was weaker (p = 0.057).
Tests 6 and 7 decide the question, with the number of tables fixed now.

- **Test 6, choosing the models.** A model that never gets the first written column wrong cannot show the effect. So each model first gets
  12 tables in the *last* way of test 5. It goes on to test 7 if at least 10 answers are finished and the first written column is
  wrong in at least 2. These tables are not used again. Asked: Nemotron 3.5 Lightning 30B (it goes on in any case, because the
  earlier tests used it), GPT-OSS 20B, Nemotron 3 Nano Omni 30B, Qwen4 35B, Inkling 2 Mini, Inkling 2 Small, Laguna XS 2.1 and
  ALLaM 2 7B. All models that were asked are reported, also those that do not go on.
- **Test 7.** 12 by 12 tables, new column order, **100 new tables for every model**, each asked in three ways. The source has one more
  column, "Check", that must be left out:
  - *last*: the word "ok" at the end. The row name is followed by the first number.
  - *apart*: the word "ok" between the row name and the first number.
  - *number*: a made-up number between the row name and the first number. No other number in the table is the same.
- **Main comparison 1 (H6).** The first written column is wrong more often in *last* than in *apart*.
- **Main comparison 2 (H7, new).** The first written column is wrong more often in *number* than in *apart*. If the model goes on with
  whatever number followed the name, then the number that should be left out is pulled in as well.
- Both use the exact McNemar test on tables that are finished in both ways, with the Holm correction over all models and both comparisons.
- **What the wrong column holds.** H6 and H7 say: in *last* it holds the first column of the source, in *number* it holds the column that
  should be left out. If instead any column of the source is as likely, both are wrong, even if the main comparisons differ.
- **Second measure:** any other column wrong, as in test 5.
- Nobody looks at the comparisons before all tables of a model are done. Answers that failed for technical reasons are asked again.
  If a free model stops being offered before its 100 tables are done, it is reported with the tables it has and marked as not finished.
- **What would prove us wrong:** no difference in main comparison 1 in Nemotron 3.5 Lightning with 100 new tables, or a difference that is
  just as large in the other columns.

**30 December 2026, before test 8 was run, and before the comparisons of test 7 were known.** Test 8 looks inside a small open model.

- **H8, some attention heads pull.** When the model has written the first row name and must write the first number, a few heads look
  at the number that followed this name in the source. If they cannot look there, the wrong number loses its pull.
- **Models.** Qwen2.5 1.5B, 3B and 7B Instruct. 20 tables choose: the smallest one that writes the right number in at least 8 tables and the
  first number of the source row in at least 2. If none does, this is the result, and the size of the tables is not changed until it fits.
- **Tables.** 12 by 12, new column order. The model gets the start of a correct answer, up to the first row name. The right number and the
  first number of the source row start with different digits.
- **Measure.** *Gap*: log-probability of the first digit of the right number minus that of the first number in the source row.
- **Step 1, 100 tables.** The gap is smaller in the way *last* than in *apart* (95% bootstrap interval of the paired difference
  without 0). The same measure as H6, but finer, because it does not need a full mistake.
- **Step 2, 50 other tables.** Find the 10 heads that look most from the last position to the first digit of the first source number.
- **Step 3, the 100 tables of step 1.** Block only this look, only in these 10 heads. Control: block the same look in 10 other heads of
  the same layers, drawn at random, 5 draws. **Main comparison:** the gap grows more with the 10 found heads than with the control.
- **Also reported:** how the right number alone changes (the heads may be needed for correct copying too), how many tables become right,
  and whether the 10 heads are induction heads. That is measured apart, on random words that are repeated, without any table.
- **What would prove us wrong:** no smaller gap in step 1, or no difference to the control in step 3.
