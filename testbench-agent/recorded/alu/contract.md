| Row | operation | result | overflow |
|---|---|---|---|
| | `operation` | `result` | `overflow` |
| 1 | 000 | A + B | **1 if out of range** ? |
| 2 | 001 | A - B | **1 if out of range** ? |
| 3 | 010 | 0 | 0 |
| 4 | 011 | 0 | 0 |
| 5 | 100 | A = B | 0 |
| 6 | 101 | A > B | 0 |
| 7 | 110 | A < B | 0 |
| 8 | 111 | A = 0 | 0 |

What the cells mean:
- A + B is `$signed(A) + $signed(B)`
- 1 if out of range is `(($signed(A) + $signed(B)) > 31) || (($signed(A) + $signed(B)) < -32)` in row 1, and `(($signed(A) - $signed(B)) > 31) || (($signed(A) - $signed(B)) < -32)` in row 2
- A - B is `$signed(A) - $signed(B)`
- A = B is `A == B`
- A = 0 is `A == 0`

5 of 5 copies had the same columns and rows, and each cell shows their most common text.
8 of 8 rows were also read by themselves, which counts more than the copies.
Not sure about row 1, overflow: the copies have '1 if out of range' (`(($signed(A) + $signed(B)) > 31) || (($signed(A) + $signed(B)) < -32)`) 4 times, '1 if out of range' (`(operation==3'b000 && (($signed(A)+$signed(B))>31 || ($signed(A)+$signed(B))<-32)) || (operation==3'b001 && (($signed(A)-$signed(B))>31 || ($signed(A)-$signed(B))<-32))`) once.
Not sure about row 2, overflow: the copies have '1 if out of range' (`(($signed(A) - $signed(B)) > 31) || (($signed(A) - $signed(B)) < -32)`) 4 times, '1 if out of range' (`(operation==3'b000 && (($signed(A)+$signed(B))>31 || ($signed(A)+$signed(B))<-32)) || (operation==3'b001 && (($signed(A)-$signed(B))>31 || ($signed(A)-$signed(B))<-32))`) once.
