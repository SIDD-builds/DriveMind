"""Re-rank semantic candidates and narrow table evidence before generation."""

import re

STOP = set(
    """a an the of and in on for to from by is are was were do does our my
your it i we you if can how many when where why what which who should would with
about company policy policies please give tell me during""".split()
)


def terms(text):
    return {w.removesuffix("s") for w in re.findall(r"[^\W_]+", text.casefold()) if w not in STOP}


def rerank(question, hits, k, minimum):
    query = terms(question)
    if not hits or not query:
        return []
    codes = {w for w in query if re.fullmatch(r"[a-z]+[0-9]+", w)}
    ranked = []
    for hit in hits:
        text = hit["text"]
        rows = [line for line in text.splitlines() if " | " in line and ":" in line]
        if rows and codes:
            rows = [row for row in rows if codes.issubset(terms(row))]
            if not rows:
                continue
        if rows:
            # Each labelled table row is self-contained. Keep the strongest key matches.
            weights = [len(query & terms(line)) for line in rows]
            if max(weights) >= 2:
                text = "\n".join(
                    line for line, w in zip(rows, weights, strict=True) if w == max(weights)
                )
        shared = query & terms(text)
        # Admit a weaker vector match only for strong multi-term evidence.
        if hit["score"] < minimum and (len(shared) < 2 or len(shared) / len(query) < 0.5):
            continue
        if not shared and hit["score"] < 0.60:
            continue
        score = hit["score"] + 0.20 * len(shared) / len(query)
        ranked.append((score, hit | {"text": text}))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [hit for score, hit in ranked[:k] if score >= ranked[0][0] - 0.09]
