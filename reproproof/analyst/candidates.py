"""Optional corpus-only candidate channels. No relevance labels or remote model downloads."""

from collections import Counter, defaultdict
import math
import re
from ..rag import _tokens


def terms(text):
    normalized = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", text.casefold())
    for word in _tokens(normalized):
        if len(word) > 5 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif len(word) > 5 and word.endswith("ing"):
            word = word[:-3]
        elif len(word) > 4 and word.endswith(("ed", "es")):
            word = word[:-2]
        elif len(word) > 4 and word.endswith("s"):
            word = word[:-1]
        yield word


class CandidateIndex:
    def __init__(self, docs):
        self.ids = list(docs)
        self.postings = defaultdict(list)
        self.acronyms = defaultdict(Counter)
        self.latent = None
        self.freq = []
        for i, d in enumerate(docs.values()):
            text = d["title"] + " " + d["text"]
            bag = Counter(terms(text))
            bag.update(terms(d["title"]))
            self.freq.append(bag)
            for t, n in bag.items():
                self.postings[t].append((i, n))
            for m in re.finditer(
                r"((?:[A-Za-z-]+[ ]+){1,7}[A-Za-z-]+)\s*\(([A-Z][A-Z0-9-]{1,9})\)", text
            ):
                initials = re.sub("[^A-Z]", "", m[2])
                words = m[1].split()
                if (
                    len(initials) >= 2
                    and "".join(w[0].upper() for w in words[-len(initials) :])
                    == initials
                ):
                    self.acronyms[m[2].lower()].update(
                        terms(" ".join(words[-len(initials) :]))
                    )
        self.idf = {
            k: math.log1p((len(self.ids) - len(v) + 0.5) / (len(v) + 0.5))
            for k, v in self.postings.items()
        }

    def bag(self, query):
        wanted = Counter(terms(query))
        for term in list(wanted):
            for expansion, _ in self.acronyms.get(term, Counter()).most_common(6):
                wanted[expansion] += 0.5
        return wanted

    def lexical(self, query, depth):
        scores = Counter()
        for t, w in self.bag(query).items():
            for i, n in self.postings.get(t, ()):
                scores[i] += (
                    w
                    * self.idf[t]
                    * (1 + math.log(n))
                    / (1 + 0.03 * math.sqrt(len(self.freq[i])))
                )
        return [
            self.ids[i]
            for i, _ in sorted(scores.items(), key=lambda p: (-p[1], self.ids[p[0]]))[
                :depth
            ]
        ]

    def semantic(self, query, depth):
        import numpy as np

        if self.latent is None:
            vocab = sorted(
                (t for t, rows in self.postings.items() if len(rows) >= 2),
                key=lambda t: (-len(self.postings[t]), t),
            )[:4096]
            if not vocab:
                return []
            if len(self.ids) * len(vocab) > 25_000_000:
                raise ValueError(
                    "Corpus exceeds the in-memory latent candidate index limit"
                )
            positions = {t: i for i, t in enumerate(vocab)}
            x = np.zeros((len(self.ids), len(vocab)), dtype=np.float32)
            for t, j in positions.items():
                for i, n in self.postings[t]:
                    x[i, j] = (1 + math.log(n)) * self.idf[t]
            x /= np.maximum(np.linalg.norm(x, axis=1, keepdims=True), 1e-9)
            k = min(96, *x.shape)
            rng = np.random.default_rng(419)
            basis, _ = np.linalg.qr(
                x @ rng.standard_normal((len(vocab), k), dtype=np.float32)
            )
            basis, _ = np.linalg.qr(x @ (x.T @ basis))
            _, _, vt = np.linalg.svd(basis.T @ x, full_matrices=False)
            z = x @ vt.T
            z /= np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-9)
            self.latent = (positions, vt, z)
        vocab, vt, z = self.latent
        q = np.zeros(len(vocab), dtype=np.float32)
        for t, w in self.bag(query).items():
            if t in vocab:
                q[vocab[t]] = w * self.idf[t]
        if not q.any():
            return []
        scores = z @ (vt @ q)
        return [self.ids[i] for i in np.argsort(-scores, kind="stable")[:depth]]
