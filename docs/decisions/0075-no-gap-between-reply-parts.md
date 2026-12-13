# 0075 — Not a millisecond of deliberate delay: the parts of a reply go back to back

Status: accepted (2026-12-12, founder: "nothing else should even delay deliberately, even for milliseconds"). Supersedes the 300 ms
part gap of ADR 0068; everything else in 0068 stands.

## Context
After ADR 0068 the only deliberate waits left were 300 ms between the parts of one reply, 300 ms between a reaction and the reply,
and a "typing..." call to Meta before every later part (a real round trip of 0.3–1 s each, holding the next part back).

## Decision
- `part_gap` is 0 for every shop (migration 0053, the defaults); the reaction uses the same gap instead of a fixed 300 ms.
- A "typing..." between parts is planned only when a gap is configured.
- Order is kept by the send queue, not by waiting: one chat's sends share an ordering key, run one at a time in (run_at, id) order,
  and each starts only after Meta accepted the previous one.
- The pacing code (log-normal timings, caps, keep-alive typing) stays: a shop's timing can still be set as data.

## Consequences
A three-part reply reaches the customer as fast as Meta accepts three messages. If WhatsApp ever shows parts out of order, a small
`part_gap` per shop brings it back without code.
