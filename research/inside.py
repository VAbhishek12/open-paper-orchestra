"""Test 8 of research/PLAN.md: which attention heads pull the first number of a row, and what happens when they cannot look?

Needs PyTorch and transformers. Made for the notebook research/look_inside.ipynb, which runs on a free Kaggle GPU.
"""
from __future__ import annotations

import gc
import random
import re

from research.slips import extra, make, prompt, target

SIZE, HEADS, DRAWS = 12, 10, 5
CHOOSE, MAIN, FIND = range(0, 20), range(1000, 1100), range(2000, 2050)  # tables of the three parts, never mixed


# ------------------------------------------------------------------ tables (no PyTorch needed)
def table(seed: int) -> dict:
    """The first column to write is not the first of the source, and the two numbers in question start with different digits."""
    for more in range(1000):
        t = make(8_000_000 + seed * 1000 + more, SIZE, SIZE)
        right, pulled = numbers(t)
        if right != pulled and right[0] != pulled[0] and extra(t)[0][0] != right[0]:
            return t
    raise RuntimeError("no table found")


def numbers(t: dict) -> tuple[str, str]:
    """The right first number of the first row, and the one that follows the row name in the source."""
    return t["cells"][0][t["cols"].index(target(t, "columns")[1][0])], t["cells"][0][0]


def beginning(t: dict) -> str:
    """The correct LaTeX answer up to the first number."""
    cols = target(t, "columns")[1]
    return "\n".join([r"\begin{tabular}{l" + "c" * SIZE + "}", r"\hline",
                      "Method & " + " & ".join(cols) + r" \\", r"\hline", f"{t['rows'][0]} & "])


def place(text: str, t: dict, number: str) -> int:
    """Where the number stands in the source row, as a position in the text."""
    row = re.search(rf"^\| {t['rows'][0]} \|.*$", text, re.M)
    return row.start() + row.group().index(f"| {number} |") + 2


# ------------------------------------------------------------------ the model
class Inside:
    def __init__(self, name: str, **how):
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer
        self.torch, self.name = torch, name
        gc.collect()  # the model before this one keeps its GPU memory until Python has cleaned up
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        gpus = torch.cuda.device_count()
        if how.get("device_map") == "auto" and gpus > 1:  # leave room on every GPU for the attention tables
            how.setdefault("max_memory", {i: torch.cuda.get_device_properties(i).total_memory - 3 * 2**30 for i in range(gpus)})
        self.tok = AutoTokenizer.from_pretrained(name)
        self.model = AutoModelForCausalLM.from_pretrained(name, attn_implementation="eager", **how).eval()
        self.layers = self.model.model.layers
        self.heads = self.model.config.num_attention_heads
        self.device = self.model.get_input_embeddings().weight.device

    def text(self, t: dict, way: str) -> str:
        chat = [{"role": "user", "content": prompt(t, "columns", way)}]
        return self.tok.apply_chat_template(chat, tokenize=False, add_generation_prompt=True) + beginning(t)

    def tokens(self, text: str):
        got = self.tok(text, return_offsets_mapping=True, add_special_tokens=False)
        return self.torch.tensor([got["input_ids"]], device=self.device), got["offset_mapping"]

    def digit(self, d: str) -> int:
        ids = self.tok(d, add_special_tokens=False)["input_ids"]
        assert len(ids) == 1, "this model does not write digits one by one"
        return ids[0]

    def spot(self, text: str, offsets, t: dict, number: str) -> int:
        """The token with the first digit of the number in the source row."""
        at = place(text, t, number)
        return next(i for i, (a, b) in enumerate(offsets) if a <= at < b)

    def look(self, ids) -> tuple:
        """(log-probabilities of the next token, what every head looks at from the last position: layer x head x token)"""
        torch, rows, hooks = self.torch, [], []
        for layer in self.layers:
            hooks.append(layer.self_attn.register_forward_hook(lambda m, a, out: rows.append(out[1][0, :, -1].float().cpu())))
        try:
            with torch.no_grad():
                out = self.model(ids, use_cache=False, logits_to_keep=1).logits[0, -1].float().log_softmax(-1).cpu()
        finally:
            for h in hooks:
                h.remove()
        return out, torch.stack(rows)

    def next(self, ids, block: list | None = None, spot: int = -1):
        """Next token, as log-probabilities. The (layer, head) pairs in `block` cannot look from the last position to `spot`."""
        torch, hooks, by = self.torch, [], {}
        for layer, head in block or []:
            by.setdefault(layer, []).append(head)

        def hook(heads):
            def change(module, args, kw):
                n, like = ids.shape[1], kw["hidden_states"] if "hidden_states" in kw else args[0]
                low = torch.finfo(like.dtype).min
                mask = torch.full((n, n), low, dtype=like.dtype, device=like.device).triu(1).repeat(1, self.heads, 1, 1)
                mask[0, heads, -1, spot] = low
                return args, {**kw, "attention_mask": mask}
            return change
        for layer, heads in by.items():
            hooks.append(self.layers[layer].self_attn.register_forward_pre_hook(hook(heads), with_kwargs=True))
        try:
            with torch.no_grad():
                return self.model(ids, use_cache=False, logits_to_keep=1).logits[0, -1].float().log_softmax(-1).cpu()
        finally:
            for h in hooks:
                h.remove()

    # -------------------------------------------------------------- the steps
    def ask(self, seed: int, way: str, block: list | None = None) -> dict:
        t = table(seed)
        text = self.text(t, way)
        ids, offsets = self.tokens(text)
        right, pulled = numbers(t)
        p = self.next(ids, block, self.spot(text, offsets, t, pulled) if block else -1)
        first = self.tok.decode([int(p.argmax())]).strip()
        r, w = float(p[self.digit(right[0])]), float(p[self.digit(pulled[0])])
        return {"seed": seed, "way": way, "gap": r - w, "p_right": r, "p_pulled": w, "right": first == right[0],
                "pulled": first == pulled[0], "left_out": way == "number" and first == extra(t)[0][0]}

    def find(self, seeds=FIND, progress=lambda x: x):
        """Step 2: how much every head looks at the first source number, as a mean over the tables. layer x head"""
        total = 0
        for seed in progress(seeds):
            t = table(seed)
            text = self.text(t, "last")
            ids, offsets = self.tokens(text)
            total = total + self.look(ids)[1][:, :, self.spot(text, offsets, t, numbers(t)[1])]
        return total / len(seeds)

    def induction(self, rounds: int = 20, length: int = 50, seed: int = 0):
        """Random tokens, written twice. How much does every head look at what came after the token the first time?"""
        torch, rng, total = self.torch, random.Random(seed), 0
        for _ in range(rounds):
            once = [rng.randrange(1000, 50_000) for _ in range(length)]
            n = rng.randrange(5, length - 1)
            ids = torch.tensor([once + once[:n + 1]], device=self.device)
            total = total + self.look(ids)[1][:, :, n + 1]
        return total / rounds


def strongest(score, n: int = HEADS) -> list[tuple[int, int]]:
    order = score.flatten().argsort(descending=True)[:n].tolist()
    return [divmod(i, score.shape[1]) for i in order]


def others(found: list[tuple[int, int]], heads: int, draw: int) -> list[tuple[int, int]]:
    """The control: as many heads in the same layers, drawn from those that were not found."""
    rng, out = random.Random(draw), []
    for layer in sorted({a for a, _ in found}):
        n = sum(a == layer for a, _ in found)
        free = [h for h in range(heads) if (layer, h) not in found]
        out += [(layer, h) for h in rng.sample(free, min(n, len(free)))]
    return out


# ------------------------------------------------------------------ reading the results
def change(rows: list[dict], base: list[dict], what: str = "gap") -> dict:
    """Mean paired difference (rows minus base, by table) with its 95% bootstrap interval."""
    import statistics as st

    from research.nextnumber import interval
    b = {r["seed"]: r[what] for r in base}
    d = [r[what] - b[r["seed"]] for r in rows]
    lo, hi = interval(d)
    return {"tables": len(d), "mean": st.fmean(d), "low": lo, "high": hi, "clear": lo > 0 or hi < 0}


def average(draws: list[list[dict]], what: str = "gap") -> list[dict]:
    """The control draws of every table become one value, so that a table counts once."""
    return [{"seed": same[0]["seed"], what: sum(r[what] for r in same) / len(same)} for same in zip(*draws, strict=True)]


def fits(rows: list[dict]) -> bool:
    """The rule that chooses the model: right in at least 8 of 20 tables, pulled in at least 2."""
    return sum(r["right"] for r in rows) >= 8 and sum(r["pulled"] for r in rows) >= 2
