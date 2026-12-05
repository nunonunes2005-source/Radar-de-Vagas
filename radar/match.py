"""Estimativa de match entre uma vaga e o perfil configurado."""
from __future__ import annotations

import re

from .texto import contem, normalizar

_REMOTO = re.compile(r"\b(remote|remoto|remota|anywhere|home office|teletrabalho|"
                     r"work from home|wfh|100 remoto|fully remote)\b")
_HIBRIDO = re.compile(r"\b(hibrido|hibrida|hybrid)\b")
_PRESENCIAL = re.compile(r"\b(presencial|on site|onsite|in office|in person)\b")

ROTULO_MODELO = {"remoto": "Remoto", "hibrido": "Híbrido",
                 "presencial": "Presencial", "desconhecido": "—"}


def detetar_modelo(vaga: dict) -> str:
    if vaga.get("modelo") in ROTULO_MODELO:
        return vaga["modelo"]
    # título/local primeiro (mais fiável), depois a descrição
    for texto in (f"{vaga.get('titulo', '')} {vaga.get('local', '')}",
                  vaga.get("descricao", "")[:3000]):
        n = normalizar(texto)
        if _HIBRIDO.search(n):
            return "hibrido"
        if _REMOTO.search(n):
            return "remoto"
        if _PRESENCIAL.search(n):
            return "presencial"
    return "desconhecido"


def excluida(vaga: dict, perfil: dict) -> str | None:
    titulo = normalizar(vaga.get("titulo"))
    for termo in perfil.get("excluir") or []:
        if contem(titulo, termo):
            return termo
    return None


def calcular(vaga: dict, perfil: dict) -> tuple[int, list[str]]:
    """Devolve (pontuação 0-100, motivos)."""
    motivos: list[str] = []
    titulo = normalizar(vaga.get("titulo"))
    corpo = normalizar(" ".join([vaga.get("titulo", ""), vaga.get("descricao", ""),
                                 " ".join(vaga.get("tags") or [])]))

    termo = excluida(vaga, perfil)
    if termo:
        return 0, [f"exclui: “{termo}”"]

    # 1) Cargo (40)
    cargos = perfil.get("cargos_alvo") or []
    pts_cargo = 0
    if any(contem(titulo, c) for c in cargos):
        pts_cargo = 40
        motivos.append("cargo alinhado")
    elif cargos:
        palavras_t = set(titulo.split())
        melhor = max(len(set(normalizar(c).split()) & palavras_t) / len(normalizar(c).split())
                     for c in cargos)
        pts_cargo = round(25 * melhor)
        if pts_cargo:
            motivos.append("cargo parecido")

    # 2) Senioridade (10)
    senioridades = perfil.get("senioridade") or []
    if any(contem(titulo, s) for s in senioridades):
        pts_sen = 10
        motivos.append("senioridade")
    else:
        pts_sen = 4

    # 3) Competências (25)
    comps = perfil.get("competencias") or []
    achadas = [c for c in comps if contem(corpo, c)]
    pts_comp = round(25 * min(1.0, len(achadas) / min(len(comps), 5))) if comps else 12
    if achadas:
        motivos.append("competências: " + ", ".join(achadas[:5]))

    # 4) Modelo de trabalho (15)
    modelo = detetar_modelo(vaga)
    preferidos = perfil.get("modelos_trabalho") or []
    if not preferidos or modelo in preferidos:
        pts_mod = 15
        if modelo != "desconhecido":
            motivos.append(ROTULO_MODELO[modelo].lower())
    elif modelo == "desconhecido":
        pts_mod = 7
    else:
        pts_mod = 0
        motivos.append(f"modelo {ROTULO_MODELO[modelo].lower()} (fora da preferência)")

    # 5) Localização (10)
    locais = perfil.get("localizacoes") or []
    local = normalizar(vaga.get("local"))
    if not locais or any(contem(local, l) for l in locais):
        pts_loc = 10
    elif modelo == "remoto" and (not local or any(
            contem(local, w) for w in ("worldwide", "anywhere", "global", "mundo"))):
        pts_loc = 10
        motivos.append("remoto global")
    elif local:
        # local indicado e fora dos aceites: em vagas remotas costuma ser restrição de
        # país (ex.: "United States"), por isso penaliza em vez de só não somar
        pts_loc = -40
        motivos.append("local fora dos aceites")
    else:
        pts_loc = 0

    total = pts_cargo + pts_sen + pts_comp + pts_mod + pts_loc
    return max(0, min(100, total)), motivos
