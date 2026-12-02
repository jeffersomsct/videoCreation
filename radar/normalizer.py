from __future__ import annotations

import re
import unicodedata


def normalize_key(value: str) -> str:
    """Normaliza nomes para agrupamento inicial de itens semelhantes.

    Nesta primeira versão o agrupamento é textual exato após normalização;
    embeddings e similaridade semântica ficam para uma fase posterior.
    """
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = value.casefold()
    value = re.sub(r"https?://\S+", " ", value)
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())
