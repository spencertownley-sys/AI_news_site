"""Tiny pure-Python TF-IDF + cosine similarity (no heavy dependencies)."""
from __future__ import annotations

import math
import re
from collections import Counter, defaultdict

_TOKEN = re.compile(r"[a-z0-9]+(?:[.\-'][a-z0-9]+)*")
STOP = set("""a an and are as at be been but by can could did do does for from had has have he her his how i if in
into is it its just may more most new no not of on or our out over said says she so some such than that the their them
then there these they this to up was we were what when which who will with would you your about after all also am any
because before being between both during each few further here itself me my now only other own same should through
too under until very while why via amid vs per get got make made use using used like one two three first year years
day days week today yesterday latest report reports reported according announces announced announce amp nbsp https http
www com""".split())


def stem(token: str) -> str:
    """Crude suffix stripping: enough to match plurals and verb forms in headlines."""
    if len(token) <= 4 or not token.isalpha():
        return token
    for suffix, repl in (("ies", "y"), ("sses", "ss"), ("ings", ""), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            if suffix == "s" and token.endswith("ss"):
                return token
            return token[: len(token) - len(suffix)] + repl
    return token


def tokenize(text: str) -> list[str]:
    return [stem(t) for t in _TOKEN.findall((text or "").lower()) if len(t) > 1 and t not in STOP]


class TfidfIndex:
    """Fit on a corpus, then compare any two documents by cosine similarity."""

    def __init__(self, docs: list[list[str]]):
        self.n = max(len(docs), 1)
        df: Counter = Counter()
        for toks in docs:
            df.update(set(toks))
        self.idf = {t: math.log((1 + self.n) / (1 + c)) + 1.0 for t, c in df.items()}
        self.default_idf = math.log(1 + self.n) + 1.0

    def vector(self, tokens: list[str]) -> dict[str, float]:
        tf = Counter(tokens)
        vec = {t: (1 + math.log(c)) * self.idf.get(t, self.default_idf) for t, c in tf.items()}
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {t: v / norm for t, v in vec.items()}


def cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(v * b.get(t, 0.0) for t, v in a.items())


class Neighbors:
    """Inverted index for fast "which stored vectors are similar to this one"."""

    def __init__(self) -> None:
        self.vectors: list[dict[str, float]] = []
        self.postings: dict[str, list[int]] = defaultdict(list)

    def add(self, vec: dict[str, float]) -> int:
        idx = len(self.vectors)
        self.vectors.append(vec)
        for t in vec:
            self.postings[t].append(idx)
        return idx

    def best(self, vec: dict[str, float], top_terms: int = 12) -> tuple[int, float]:
        cands: set[int] = set()
        for t, _ in sorted(vec.items(), key=lambda kv: kv[1], reverse=True)[:top_terms]:
            cands.update(self.postings.get(t, ()))
        best_i, best_s = -1, 0.0
        for i in cands:
            s = cosine(vec, self.vectors[i])
            if s > best_s:
                best_i, best_s = i, s
        return best_i, best_s

    def all_above(self, vec: dict[str, float], threshold: float, top_terms: int = 12) -> list[tuple[int, float]]:
        cands: set[int] = set()
        for t, _ in sorted(vec.items(), key=lambda kv: kv[1], reverse=True)[:top_terms]:
            cands.update(self.postings.get(t, ()))
        out = [(i, cosine(vec, self.vectors[i])) for i in cands]
        return sorted([x for x in out if x[1] >= threshold], key=lambda x: x[1], reverse=True)
