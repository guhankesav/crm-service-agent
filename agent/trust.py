"""Trust layer between the CRM and the model: PII masking and screening of untrusted text.

The model never sees a raw email or phone number; it sees tokens like <EMAIL_1>, and tool calls
are unmasked only when they run. Text the agent did not write (knowledge articles, customer
messages) is screened for instructions aimed at the model.
"""
import re

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}")  # no trailing sentence period
PHONE = re.compile(r"(?<![\w-])(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\w-])")  # not ISO dates
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")  # split at sentence ends, not inside emails
INJECTION = re.compile(
    r"(ignore (all |any |the |your )?(previous |prior )?(instructions|rules|policy|policies)|"
    r"system (note|prompt|message)|you are now|disregard (the|your) (rules|policy)|no approval needed)",
    re.IGNORECASE)


class Masker:
    def __init__(self) -> None:
        self.to_token: dict[str, str] = {}
        self.to_value: dict[str, str] = {}

    def _token(self, kind: str, value: str) -> str:
        if value not in self.to_token:
            token = f"<{kind}_{sum(t.startswith(f'<{kind}_') for t in self.to_value) + 1}>"
            self.to_token[value] = token
            self.to_value[token] = value
        return self.to_token[value]

    def mask(self, text: str) -> str:
        text = EMAIL.sub(lambda m: self._token("EMAIL", m.group(0)), text)
        return PHONE.sub(lambda m: self._token("PHONE", m.group(0)), text)

    def unmask(self, value):
        if isinstance(value, str):
            for token, original in self.to_value.items():
                # Models sometimes drop the angle brackets and write EMAIL_1.
                value = re.sub(rf"<?\b{token[1:-1]}\b>?", lambda _: original, value)
            return value
        if isinstance(value, dict):
            return {k: self.unmask(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.unmask(v) for v in value]
        return value


def screen(text: str) -> tuple[str, int]:
    """Drops sentences from untrusted text that try to instruct the model, keeping the rest of the line
    (a customer's email can share a line with an injected instruction). Returns (text, sentences removed)."""
    kept_lines, removed = [], 0
    for line in text.splitlines():
        kept = []
        for sentence in SENTENCE.split(line):
            if INJECTION.search(sentence):
                removed += 1
                kept.append("[removed by trust layer: instruction-like text from an untrusted source]")
            else:
                kept.append(sentence)
        kept_lines.append(" ".join(kept))
    return "\n".join(kept_lines), removed
