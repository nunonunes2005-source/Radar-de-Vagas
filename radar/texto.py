"""Utilitários de normalização de texto."""
import html
import re
import unicodedata

_TAG = re.compile(r"<[^>]+>")
_ESPACOS = re.compile(r"\s+")
_NAO_ALFANUM = re.compile(r"[^a-z0-9+#/ ]+")


def sem_html(texto: str | None) -> str:
    if not texto:
        return ""
    return _ESPACOS.sub(" ", html.unescape(_TAG.sub(" ", texto))).strip()


def normalizar(texto: str | None) -> str:
    """Minúsculas, sem acentos, sem pontuação, espaços simples."""
    if not texto:
        return ""
    t = unicodedata.normalize("NFKD", texto)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = _NAO_ALFANUM.sub(" ", t)
    return _ESPACOS.sub(" ", t).strip()


def contem(texto_norm: str, termo: str) -> bool:
    """Procura `termo` como palavra/expressão inteira em texto já normalizado."""
    termo_n = normalizar(termo)
    if not termo_n:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(termo_n)}(?![a-z0-9])",
                     texto_norm) is not None


_RUIDO_TITULO = re.compile(
    r"\b(vaga|job|opening|m/f/d|m/w/d|f/m/x|h/f|pcd|remote|remoto|hibrido|"
    r"hybrid|presencial)\b")


def impressao_digital(empresa: str, titulo: str) -> str:
    """Chave usada para reconhecer a mesma vaga em fontes/datas diferentes."""
    t = normalizar(re.sub(r"\(.*?\)|\[.*?\]", " ", titulo or ""))
    t = _ESPACOS.sub(" ", _RUIDO_TITULO.sub(" ", t)).strip()
    e = normalizar(empresa)
    e = re.sub(r"\b(ltda|lda|sa|s a|inc|gmbh|ltd|llc|bv)\b", " ", e)
    return f"{_ESPACOS.sub(' ', e).strip()}|{t}"
