A wrong answer, which has to be refused. It has the same mistake as sat_add_buggy.sv:
it saturates only when both top bits are set, and wraps otherwise.

```rattle
if a >= 128 && b >= 128 { 255 } else { a.wrapping_add(b) }
```
```antt
pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic
```
