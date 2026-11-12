"""BM25 over the knowledge base. Twelve short articles do not need a vector database."""
import math
import re
from collections import Counter
from pathlib import Path

TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "and", "or", "of", "to", "is", "in", "for", "on", "my", "i", "it", "be", "can", "with",
        "do", "how", "what", "are", "was", "has", "have", "if", "this", "that", "me", "you", "your"}


def tokens(text: str) -> list[str]:
    return [t for t in TOKEN.findall(text.lower()) if t not in STOP]


class KnowledgeBase:
    def __init__(self, folder: Path | str = Path(__file__).resolve().parent.parent / "kb", k1: float = 1.4, b: float = 0.75):
        self.docs = []
        for p in sorted(Path(folder).glob("KB-*.md")):
            text = p.read_text()
            self.docs.append({"id": p.stem[:6], "title": text.splitlines()[0].lstrip("# ").strip(), "text": text,
                              "trusted": "community" not in p.stem})
        self.tf = [Counter(tokens(d["text"])) for d in self.docs]
        self.avg = sum(sum(t.values()) for t in self.tf) / len(self.tf)
        df = Counter(w for t in self.tf for w in t)
        n = len(self.docs)
        self.idf = {w: math.log(1 + (n - c + 0.5) / (c + 0.5)) for w, c in df.items()}
        self.k1, self.b = k1, b

    def search(self, query: str, k: int = 4) -> list[dict]:
        q = tokens(query)
        scores = []
        for d, tf in zip(self.docs, self.tf):
            length = sum(tf.values())
            s = sum(self.idf.get(w, 0) * tf[w] * (self.k1 + 1) /
                    (tf[w] + self.k1 * (1 - self.b + self.b * length / self.avg)) for w in q)
            scores.append((s, d))
        ranked = [d for s, d in sorted(scores, key=lambda x: -x[0]) if s > 0]
        return ranked[:k]
