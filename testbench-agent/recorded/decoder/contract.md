| Row | G1 | ~G2A | ~G2B | C | B | A | Y0 | Y1 | Y2 | Y3 | Y4 | Y5 | Y6 | Y7 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| | `g1` | `g2a_n` | `g2b_n` | `sel[2]` | `sel[1]` | `sel[0]` | `y_n[0]` | `y_n[1]` | `y_n[2]` | `y_n[3]` | `y_n[4]` | `y_n[5]` | `y_n[6]` | `y_n[7]` |
| 1 | X | H | X | X | X | X | H | H | H | H | H | H | H | H |
| 2 | X | X | H | X | X | X | H | H | H | H | H | H | H | H |
| 3 | L | X | X | X | X | X | H | H | H | H | H | H | H | H |
| 4 | H | L | L | L | L | L | L | H | H | H | H | H | H | H |
| 5 | H | L | L | L | L | H | H | **H** ? | **L** ? | H | H | H | H | H |
| 6 | H | L | L | L | H | L | H | **L** ? | **H** ? | H | H | H | H | H |
| 7 | H | L | L | L | H | H | H | H | H | L | H | H | H | H |
| 8 | H | L | L | H | L | L | H | H | H | H | L | H | H | H |
| 9 | H | L | L | H | L | H | H | H | H | H | H | **H** ? | H | **L** ? |
| 10 | H | L | L | H | H | L | H | H | H | H | H | **H** ? | **L** ? | H |
| 11 | H | L | L | H | H | H | H | H | H | H | **H** ? | **L** ? | H | **H** ? |

What the cells mean:
- X is don't care
- H is `1`
- L is `0`

5 of 5 copies had the same columns and rows, and each cell shows their most common text.
11 of 11 rows were also read by themselves, which counts more than the copies.
Not sure about row 5, Y1: the copies have 'H' (`1`) 4 times, 'L' (`0`) once. The row by itself has 'H'.
Not sure about row 5, Y2: the copies have 'L' (`0`) 4 times, 'H' (`1`) once. The row by itself has 'L'.
Not sure about row 6, Y1: the copies have 'L' (`0`) 4 times, 'H' (`1`) once. The row by itself has 'L'.
Not sure about row 6, Y2: the copies have 'H' (`1`) 4 times, 'L' (`0`) once. The row by itself has 'H'.
Not sure about row 9, Y5: the copies have 'H' (`1`) 4 times, 'L' (`0`) once. The row by itself has 'H'.
Not sure about row 9, Y7: the copies have 'L' (`0`) 4 times, 'H' (`1`) once. The row by itself has 'L'.
Not sure about row 10, Y5: the copies have 'H' (`1`) 4 times, 'L' (`0`) once. The row by itself has 'H'.
Not sure about row 10, Y6: the copies have 'L' (`0`) 4 times, 'H' (`1`) once. The row by itself has 'L'.
Not sure about row 11, Y4: the copies have 'H' (`1`) 4 times, 'L' (`0`) once. The row by itself has 'H'.
Not sure about row 11, Y5: the copies have 'L' (`0`) 3 times, 'H' (`1`) 2 times. The row by itself has 'L'.
Not sure about row 11, Y7: the copies have 'H' (`1`) 4 times, 'L' (`0`) once. The row by itself has 'H'.
