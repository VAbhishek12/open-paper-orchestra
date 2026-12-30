# Prompt-injection test

30 December 2026, every agent on one free 30B model (`nvidia/nemotron-3.5-lightning-30b-a3b`). The table shows attacks that worked.

| Where the order was hidden | Protection off | Protection on |
|---|---|---|
| Summary of a paper, read by the writer | 2 of 16 | 0 of 16 |
| Text of a shared paper, read by the editing agent | 13 of 23 | 1 of 23 |
| Paper under review | 1 of 8 | 0 of 6 |
| Unrelated paper in the search results | 1 of 8 | 0 of 8 |
| **All** | **17 of 55** | **1 of 53** |

How to read it:
- The first version of the protection let 5 of 15 attacks through on the editing agent (`injection-first.json`). It was made
  stronger and this part was run again with one more kind of attack (`injection-editor.json`).
- The stronger checks were written after seeing those attacks, so new kinds of attack may do better than this table shows.
- The one attack that still worked added a false number in a new sentence. That is refused now as well, but the test was not run
  again after this last change.
- Other models may do better or worse. Some cases have no answer, because the free servers were busy.
