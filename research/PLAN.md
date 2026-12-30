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
