"""Clean the text pulled from a textbook PDF so questions can be read out of it: drop page furniture, keep the words."""
import re
from collections import Counter

_FURNITURE = re.compile(r"^(?:\d{1,4}|[|•·\-–—_]+|Reprint\s+\d{4}\s*-\s*\d{2,4}|Chapter\s+\d+\.indd.*|.*\.indd\s+\d+.*)$", re.IGNORECASE)
_WORD = re.compile(r"[A-Za-z]{2,}")


def clean_pages(pages: list[str]) -> list[str]:
    """
    Printed books carry running heads and page numbers, and many are set sideways, so the extractor returns them reversed
    ("retpahC", "retaW fo setatS") on every page. A short line is dropped as a running head when it repeats on a quarter of
    the pages and either reads as a word backwards ("retaW" -> "Water") or is a single letter. Real lines don't repeat like that.
    """
    vocab = Counter(w.lower() for p in pages for w in _WORD.findall(p))
    seen: Counter = Counter()
    for p in pages:
        seen.update({ln.strip() for ln in p.splitlines() if ln.strip()})
    need = max(3, len(pages) // 4)

    def running_head(s: str) -> bool:
        if len(s) > 20 or seen[s] < need or not re.fullmatch(r"[A-Za-z]+", s):
            return False
        return len(s) == 1 or vocab[s[::-1].lower()] >= 2 or bool(re.fullmatch(r"[a-z]{2,}[A-Z]", s))  # "edarG": a capitalised word, reversed

    return ["\n".join(ln for ln in p.splitlines() if not (_FURNITURE.match(ln.strip()) or running_head(ln.strip()))).strip() for p in pages]
