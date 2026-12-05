"""Fontes de vagas.

Cada fonte devolve uma lista de dicionários com o formato:
    fonte, id_externo, titulo, empresa, local, modelo (opcional), url,
    descricao, tags (lista), publicada_em (AAAA-MM-DD ou None)

Só são usadas APIs públicas / feeds abertos. O LinkedIn e o Indeed não têm API
pública de pesquisa e proíbem scraping; as vagas do LinkedIn entram pelos alertas
que chegam por e-mail (ver linkedin_email.py) ou com `radar adicionar`.
"""
from __future__ import annotations

import json
import logging
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import requests

from .texto import contem, normalizar, sem_html

log = logging.getLogger("radar.fontes")
UA = {"User-Agent": "RadarDeVagas/1.0 (+uso pessoal)"}
TIMEOUT = 25


def _data(valor) -> str | None:
    if valor in (None, ""):
        return None
    try:
        if isinstance(valor, (int, float)):
            if valor > 1e12:  # milissegundos
                valor /= 1000
            return datetime.fromtimestamp(valor, tz=timezone.utc).date().isoformat()
        s = str(valor).strip()
        if s.isdigit():
            return _data(int(s))
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            return parsedate_to_datetime(s).date().isoformat()
    except Exception:  # noqa: BLE001 - formatos de data imprevisíveis
        return None


def _get(url: str, **params):
    r = requests.get(url, params=params or None, headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    return r


def _corresponde(vaga: dict, termos: list[str]) -> bool:
    texto = normalizar(f"{vaga['titulo']} {' '.join(vaga.get('tags') or [])}")
    return any(contem(texto, t) for t in termos)


# --------------------------------------------------------------------------- #
def remotive(termos):
    for termo in termos:
        dados = _get("https://remotive.com/api/remote-jobs", search=termo).json()
        for j in dados.get("jobs", []):
            yield {
                "fonte": "remotive", "id_externo": str(j["id"]),
                "titulo": j.get("title", ""), "empresa": j.get("company_name", ""),
                "local": j.get("candidate_required_location", ""), "modelo": "remoto",
                "url": j.get("url", ""), "descricao": sem_html(j.get("description")),
                "tags": j.get("tags") or [], "publicada_em": _data(j.get("publication_date")),
            }


def remoteok(termos):
    dados = _get("https://remoteok.com/api").json()
    for j in dados:
        if not isinstance(j, dict) or "position" not in j:
            continue  # primeiro elemento é o aviso legal
        v = {
            "fonte": "remoteok", "id_externo": str(j.get("id")),
            "titulo": j.get("position", ""), "empresa": j.get("company", ""),
            "local": j.get("location", ""), "modelo": "remoto",
            "url": j.get("url", ""), "descricao": sem_html(j.get("description")),
            "tags": j.get("tags") or [], "publicada_em": _data(j.get("date")),
        }
        if _corresponde(v, termos):
            yield v


def arbeitnow(termos, paginas: int = 3):
    for pagina in range(1, paginas + 1):
        dados = _get("https://www.arbeitnow.com/api/job-board-api", page=pagina).json()
        for j in dados.get("data", []):
            v = {
                "fonte": "arbeitnow", "id_externo": j.get("slug", ""),
                "titulo": j.get("title", ""), "empresa": j.get("company_name", ""),
                "local": j.get("location", ""),
                "modelo": "remoto" if j.get("remote") else None,
                "url": j.get("url", ""), "descricao": sem_html(j.get("description")),
                "tags": (j.get("tags") or []) + (j.get("job_types") or []),
                "publicada_em": _data(j.get("created_at")),
            }
            if _corresponde(v, termos):
                yield v
        if not dados.get("links", {}).get("next"):
            break


def himalayas(termos):
    for termo in termos:
        dados = _get("https://himalayas.app/jobs/api/search", q=termo).json()
        for j in dados.get("jobs", []):
            local = ", ".join(j.get("locationRestrictions") or []) or "Worldwide"
            yield {
                "fonte": "himalayas",
                "id_externo": str(j.get("guid") or j.get("applicationLink")),
                "titulo": j.get("title", ""), "empresa": j.get("companyName", ""),
                "local": local, "modelo": "remoto",
                "url": j.get("applicationLink") or j.get("guid", ""),
                "descricao": sem_html(j.get("description") or j.get("excerpt")),
                "tags": (j.get("categories") or []) + (j.get("seniority") or []),
                "publicada_em": _data(j.get("pubDate")),
            }


_GUPY_MODELO = {"remote": "remoto", "hybrid": "hibrido", "on-site": "presencial"}


def gupy(termos):
    for termo in termos:
        dados = _get("https://portal.api.gupy.io/api/job",
                     name=termo, offset=0, limit=100).json()
        for j in dados.get("data", []):
            local = ", ".join(x for x in (j.get("city"), j.get("state"), j.get("country")) if x)
            yield {
                "fonte": "gupy", "id_externo": str(j.get("id")),
                "titulo": j.get("name", ""), "empresa": j.get("careerPageName", ""),
                "local": local,
                "modelo": _GUPY_MODELO.get(j.get("workplaceType"))
                or ("remoto" if j.get("isRemoteWork") else None),
                "url": j.get("jobUrl", ""), "descricao": sem_html(j.get("description")),
                "tags": [], "publicada_em": _data(j.get("publishedDate")),
            }


def landingjobs(termos, paginas: int = 6):
    """Landing.jobs: vagas de tecnologia em Portugal e remotas na Europa."""
    from urllib.parse import urlparse
    for pagina in range(paginas):
        dados = _get("https://landing.jobs/api/v1/jobs", limit=50, offset=pagina * 50).json()
        if not isinstance(dados, list) or not dados:
            break
        for j in dados:
            url = j.get("url") or ""
            # o nome da empresa não vem na listagem; o URL é /at/<empresa>/<vaga>
            partes = urlparse(url).path.strip("/").split("/")
            empresa = partes[1].replace("-", " ").title() if len(partes) >= 3 and partes[0] == "at" else ""
            locais = []
            for loc in j.get("locations") or []:
                pais = _PAISES.get((loc.get("country_code") or "").upper(), loc.get("country_code") or "")
                locais.append(", ".join(x for x in (loc.get("city"), pais) if x))
            descricao = " ".join(sem_html(j.get(k)) for k in
                                 ("role_description", "main_requirements", "nice_to_have"))
            v = {
                "fonte": "landingjobs", "id_externo": str(j.get("id") or url),
                "titulo": j.get("title", ""), "empresa": empresa, "local": "; ".join(locais),
                "modelo": "remoto" if j.get("remote") else None,
                "url": url, "descricao": descricao.strip(), "tags": j.get("tags") or [],
                # as vagas listadas estão abertas (podem ter sido publicadas há meses),
                # por isso não se usa a data de publicação para as descartar
                "publicada_em": None,
            }
            if _corresponde(v, termos):
                yield v


# Regiões NUTS de Portugal (os códigos do EURES vêm como PT11, PT1A0, PT192…)
_NUTS_PT = {"PT11": "Norte", "PT15": "Algarve", "PT16": "Centro", "PT19": "Centro",
            "PT17": "Lisboa", "PT1A": "Grande Lisboa", "PT1B": "Península de Setúbal",
            "PT18": "Alentejo", "PT1C": "Alentejo", "PT1D": "Oeste e Vale do Tejo",
            "PT20": "Açores", "PT30": "Madeira"}
_PAISES = {"PT": "Portugal", "ES": "Spain", "FR": "France", "IE": "Ireland", "DE": "Germany",
           "NL": "Netherlands", "BE": "Belgium", "LU": "Luxembourg", "IT": "Italy"}


def _local_eures(mapa: dict | None) -> str:
    partes = []
    for pais, regioes in (mapa or {}).items():
        nomes = {_NUTS_PT.get((r or "")[:4]) for r in (regioes or []) if pais == "PT"} - {None}
        nome_pais = _PAISES.get(pais, pais)
        partes.append(f"{', '.join(sorted(nomes))}, {nome_pais}" if nomes else nome_pais)
    return "; ".join(partes)


def eures(termos, paises=("pt",), paginas: int = 2):
    """EURES (portal europeu de emprego da Comissão Europeia).

    Inclui as ofertas dos serviços públicos de emprego (em Portugal, o IEFP) e
    de empresas que recrutam na Europa. A pesquisa por palavra-chave é larga,
    por isso as vagas são depois filtradas pelo título.
    """
    url = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"
    for termo in termos:
        for pagina in range(1, paginas + 1):
            corpo = {
                "resultsPerPage": 50, "page": pagina, "sortSearch": "MOST_RECENT",
                "keywords": [{"keyword": termo, "specificSearchCode": "EVERYWHERE"}],
                "publicationPeriod": "LAST_MONTH", "occupationUris": [], "skillUris": [],
                "requiredExperienceCodes": [], "positionScheduleCodes": [], "sectorCodes": [],
                "educationAndQualificationLevelCodes": [], "positionOfferingCodes": [],
                "locationCodes": list(paises), "euresFlagCodes": [], "otherBenefitsCodes": [],
                "requiredLanguages": [], "minNumberPost": None, "sessionId": "radar-de-vagas",
            }
            r = requests.post(url, json=corpo, timeout=TIMEOUT,
                              headers={**UA, "Accept": "application/json"})
            r.raise_for_status()
            dados = r.json()
            for j in dados.get("jvs") or []:
                empregador = j.get("employer") or {}
                v = {
                    "fonte": "eures", "id_externo": str(j.get("id")),
                    "titulo": sem_html(j.get("title")),
                    "empresa": empregador.get("name") or "" if isinstance(empregador, dict) else "",
                    "local": _local_eures(j.get("locationMap")), "modelo": None,
                    "url": f"https://europa.eu/eures/portal/jv-se/jv-details/{j.get('id')}?lang=pt",
                    "descricao": sem_html(j.get("description")), "tags": [],
                    "publicada_em": _data(j.get("creationDate")),
                }
                if _corresponde(v, termos):
                    yield v
            if pagina * 50 >= int(dados.get("numberRecords") or 0):
                break


def rss(url: str, termos):
    raiz = ET.fromstring(_get(url).content)
    itens = raiz.iter("item")
    atom = "{http://www.w3.org/2005/Atom}"
    itens = list(itens) or list(raiz.iter(f"{atom}entry"))
    for it in itens:
        def campo(nome):
            el = it.find(nome) if it.find(nome) is not None else it.find(atom + nome)
            return (el.text or "").strip() if el is not None and el.text else ""
        link = campo("link")
        if not link:
            el = it.find(atom + "link")
            link = el.get("href", "") if el is not None else ""
        titulo = campo("title")
        empresa = ""
        # Muitos feeds usam "Cargo at Empresa" / "Cargo - Empresa"
        for sep in (" at ", " na ", " em ", " - ", " | "):
            if sep in titulo:
                titulo, empresa = (s.strip() for s in titulo.split(sep, 1))
                break
        v = {
            "fonte": "rss", "id_externo": campo("guid") or campo("id") or link,
            "titulo": titulo, "empresa": empresa, "local": "", "modelo": None,
            "url": link,
            "descricao": sem_html(campo("description") or campo("summary") or campo("content")),
            "tags": [], "publicada_em": _data(campo("pubDate") or campo("updated")),
        }
        if _corresponde(v, termos):
            yield v


def ficheiro_json(caminho: str, termos):
    """Lista de vagas num ficheiro JSON (útil para testes, exports ou scrapers próprios)."""
    for j in json.loads(Path(caminho).read_text(encoding="utf-8")):
        v = {"fonte": j.get("fonte", "json"), "local": "", "modelo": None,
             "descricao": "", "tags": [], "publicada_em": None, **j}
        v["id_externo"] = str(v.get("id_externo") or v.get("url"))
        if _corresponde(v, termos):
            yield v


FONTES = {"remotive": remotive, "remoteok": remoteok, "arbeitnow": arbeitnow,
          "himalayas": himalayas, "gupy": gupy, "landingjobs": landingjobs}


def recolher(cfg: dict) -> tuple[list[dict], dict[str, str]]:
    """Corre todas as fontes ativas. Devolve (vagas, erros_por_fonte)."""
    pesquisa = cfg["pesquisa"]
    termos = pesquisa["termos"]
    tarefas = [(nome, lambda f=f: f(termos))
               for nome, f in FONTES.items() if pesquisa["fontes"].get(nome)]
    if pesquisa["fontes"].get("eures"):
        paises = pesquisa.get("eures_paises") or ["pt"]
        tarefas.append(("eures", lambda: eures(termos, paises)))
    li = pesquisa.get("linkedin_email") or {}
    if li.get("ativo"):
        from .linkedin_email import linkedin_email
        # os alertas já são escolhidos por ti no LinkedIn: não se filtram pelos termos
        tarefas.append(("linkedin", lambda: linkedin_email(li)))
    tarefas += [(f"rss:{u}", lambda u=u: rss(u, termos)) for u in pesquisa.get("rss") or []]
    tarefas += [(f"json:{Path(p).name}", lambda p=p: ficheiro_json(p, termos))
                for p in pesquisa.get("ficheiros_json") or []]

    vagas, erros = [], {}
    for nome, tarefa in tarefas:
        try:
            encontradas = [v for v in tarefa() if v.get("titulo") and v.get("url")]
            log.info("%-12s %3d vagas", nome, len(encontradas))
            vagas.extend(encontradas)
        except Exception as exc:  # noqa: BLE001 - uma fonte em baixo não pára o radar
            log.warning("Fonte %s falhou: %s", nome, exc)
            erros[nome] = str(exc)[:200]
    return vagas, erros
