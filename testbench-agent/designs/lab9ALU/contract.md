# Contract of the Lab 9 ALU

The answer key has to follow this table for every value of `A`, `B` and `operation`. Nemotron copied it from
[the picture](table.png) five times. All five copies had the same rows and columns. One copy got the overflow light wrong
and was outvoted.

| operation | result | overflow |
|---|---|---|
| 000 | A + B | 1 if the true sum is above 31 or below -32 |
| 001 | A - B | 1 if the true difference is above 31 or below -32 |
| 010 | 0 | 0 |
| 011 | 0 | 0 |
| 100 | 1 if A = B, otherwise 0 | 0 |
| 101 | 1 if A > B, otherwise 0 | 0 |
| 110 | 1 if A < B, otherwise 0 | 0 |
| 111 | 1 if A = 0, otherwise 0 | 0 |

- `result` has the lowest 6 bits of a sum or difference.
- `overflow` takes A and B as signed numbers, from -32 to 31.
- `>` and `<` take A and B as unsigned numbers, from 0 to 63.
