# Contract of the Lab 9 calculator's memory

A step is 4 rising edges of `clk`. The inputs stay the same during a step, but `press` can only be on at its first edge.

Before every step that follows a reset (`!reset_n`):

| Output | Has to be |
|---|---|
| `data_out` | `entries[reads - 1]` when `reads != 0`, otherwise anything |
| `full` | `writes - reads == 8` |
| `empty` | `writes == reads` |

- `writes` counts the steps so far at which `press && write && !full`.
- `reads` counts the steps so far at which `press && !write && !empty`.
- `entries` lists `data_in` at each time that `writes` counts. `entries[0]` is the first.
