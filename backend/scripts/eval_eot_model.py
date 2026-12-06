"""Does the end-of-turn model help? Replays the labelled corpus (tests/eot_corpus.py, 61 bursts in English, Hinglish and Indian languages) through the rules alone and through
the rules plus the decision model, and prints how often a turn started before the customer had finished, how long the customer waited after finishing, how many model
calls that took and what they cost. Needs a real OpenRouter key, so it is run by you, not by the test suite:

    cd backend
    $env:EOT_API_KEY = "sk-or-..."            # PowerShell; or OPENAI_COMPAT_API_KEY, which is used when this is empty
    python scripts/eval_eot_model.py                       # the default model, typesafe/jev-1.14
    python scripts/eval_eot_model.py typesafe/jev-1.14 0.8 # another model or release probability

Read the premature rate first: a turn that starts early is a wrong answer or a wasted one. The model can only start turns EARLIER than the rules do, so a good result is a lower
wait with a premature rate that has not risen (the rules' own rate is the first line). Try a higher release probability if it rises."""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))

from tests.eot_bench import replay, summarize  # noqa: E402
from tests.eot_corpus import CORPUS  # noqa: E402

from salesai.modules.conversations import HeuristicEOT, JevEOT  # noqa: E402


class Counting(JevEOT):
    """Counts the model calls and their cost, which the replay itself does not see."""
    calls = 0
    cost = 0.0

    async def _finished(self, inp, quiet_ms):  # type: ignore[no-untyped-def]
        p, detail = await super()._finished(inp, quiet_ms)
        if detail and not detail.get("cached"):
            self.calls += 1
            self.cost += float(detail.get("model_cost_usd") or 0.0)
        return p, detail


async def run(name: str, predictor) -> None:  # type: ignore[no-untyped-def]
    out = [await replay(predictor, b) for b in CORPUS]
    s = summarize(out)
    extra = f"  model calls {predictor.calls}, cost ${predictor.cost:.5f}" if isinstance(predictor, Counting) else ""
    print(f"{name:<14} premature {s['premature_pct']:5.1f}%   wait after the last message: median {s['wait_p50_ms']:>5} ms, p95 {s['wait_p95_ms']:>5} ms, mean {s['wait_mean_ms']:>5} ms{extra}")
    if isinstance(predictor, Counting):
        rules = {o.burst for o in [await replay(HeuristicEOT(), b) for b in CORPUS] if o.premature}
        now = {o.burst for o in out if o.premature}
        print(f"               newly premature with the model: {sorted(now - rules) or 'none'};  fixed by the model: {sorted(rules - now) or 'none'}")


async def main() -> None:
    key = os.environ.get("EOT_API_KEY") or os.environ.get("OPENAI_COMPAT_API_KEY") or ""
    if not key:
        sys.exit("Set EOT_API_KEY (an OpenRouter key) first.")
    model = sys.argv[1] if len(sys.argv) > 1 else "typesafe/jev-1.14"
    p = float(sys.argv[2]) if len(sys.argv) > 2 else 0.85
    print(f"{len(CORPUS)} labelled bursts. Model {model}, release at {p}.\n")
    await run("rules only", HeuristicEOT())
    await run("rules + model", Counting(HeuristicEOT(), api_key=key, model=model, release_p=p, timeout_ms=3000))


if __name__ == "__main__":
    asyncio.run(main())
