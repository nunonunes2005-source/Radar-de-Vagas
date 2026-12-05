"""Carregamento da configuração (config.yaml)."""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

PADRAO = {
    "perfil": {
        "nome": "O meu radar",
        "iniciais": "RV",
        "cargos_alvo": ["product designer"],
        "senioridade": ["senior", "staff", "lead"],
        "competencias": [],
        "excluir": [],
        "modelos_trabalho": ["remoto", "hibrido"],
        "localizacoes": [],
        "match_minimo": 40,
    },
    "pesquisa": {
        "termos": ["product designer"],
        "fontes": {"remotive": True, "remoteok": True, "arbeitnow": True,
                   "himalayas": True, "gupy": True, "landingjobs": True,
                   "eures": True},
        "eures_paises": ["pt"],
        "linkedin_email": {"ativo": False, "servidor": "imap.gmail.com", "porta": 993,
                           "utilizador": "", "senha_env": "RADAR_GMAIL_SENHA",
                           "pasta": "INBOX", "dias": 7, "pais": "Portugal",
                           "pasta_eml": ""},
        "rss": [],
        "ficheiros_json": [],
        "dias_maximos": 30,
        "dias_republicacao": 7,
    },
    "agendamento": {"hora": "08:00"},
    "relatorio": {"pasta": "relatorios", "maximo_vagas": 50,
                  "email": {"ativo": False}},
    "dados": {"base_dados": "radar.db"},
    "candidaturas": {"dias_follow_up": 14},
    "ia": {"ativo": False, "cv": "cv.md", "modelo": "claude-opus-5-5", "esforco": "medium",
           "minimo_regras": 40, "maximo_por_execucao": 40},
}


def _fundir(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _fundir(out[k], v)
        else:
            out[k] = v
    return out


def carregar(caminho: str | os.PathLike | None = None) -> dict:
    caminho = Path(caminho or os.environ.get("RADAR_CONFIG", "config.yaml"))
    dados = {}
    if caminho.exists():
        dados = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
    cfg = _fundir(PADRAO, dados)
    base = caminho.resolve().parent
    # caminhos relativos ficam relativos à pasta do config
    for secao, chave in (("dados", "base_dados"), ("relatorio", "pasta")):
        p = Path(cfg[secao][chave])
        cfg[secao][chave] = str(p if p.is_absolute() else base / p)
    cfg["pesquisa"]["ficheiros_json"] = [
        str(p if Path(p).is_absolute() else base / p)
        for p in cfg["pesquisa"].get("ficheiros_json") or []]
    cfg["_caminho"] = str(caminho)
    return cfg
