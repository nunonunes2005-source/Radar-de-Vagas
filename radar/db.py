"""Armazenamento em SQLite (a "planilha" do radar)."""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

from . import etapas as E
from .texto import impressao_digital

ESQUEMA = """
CREATE TABLE IF NOT EXISTS vagas (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    impressao       TEXT NOT NULL UNIQUE,
    titulo          TEXT NOT NULL,
    empresa         TEXT NOT NULL DEFAULT '',
    local           TEXT NOT NULL DEFAULT '',
    modelo          TEXT NOT NULL DEFAULT 'desconhecido',
    url             TEXT NOT NULL DEFAULT '',
    fonte           TEXT NOT NULL DEFAULT '',
    descricao       TEXT NOT NULL DEFAULT '',
    tags            TEXT NOT NULL DEFAULT '[]',
    publicada_em    TEXT,
    primeira_vez    TEXT NOT NULL,
    ultima_vez      TEXT NOT NULL,
    vezes_vista     INTEGER NOT NULL DEFAULT 1,
    republicada_em  TEXT,
    match           INTEGER NOT NULL DEFAULT 0,
    motivos         TEXT NOT NULL DEFAULT '[]',
    etapa           TEXT NOT NULL DEFAULT 'nova',
    etapa_max       INTEGER NOT NULL DEFAULT 0,
    candidatada_em  TEXT,
    retorno         INTEGER NOT NULL DEFAULT 0,
    notas           TEXT NOT NULL DEFAULT '',
    atualizada_em   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS referencias (
    fonte       TEXT NOT NULL,
    id_externo  TEXT NOT NULL,
    vaga_id     INTEGER NOT NULL REFERENCES vagas(id) ON DELETE CASCADE,
    url         TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (fonte, id_externo)
);
CREATE TABLE IF NOT EXISTS historico (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    vaga_id   INTEGER NOT NULL REFERENCES vagas(id) ON DELETE CASCADE,
    etapa     TEXT NOT NULL,
    data      TEXT NOT NULL,
    nota      TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS execucoes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    inicio      TEXT NOT NULL,
    fim         TEXT,
    recolhidas  INTEGER DEFAULT 0,
    novas       INTEGER DEFAULT 0,
    republicadas INTEGER DEFAULT 0,
    erros       TEXT DEFAULT '{}',
    relatorio   TEXT
);
CREATE INDEX IF NOT EXISTS idx_vagas_etapa ON vagas(etapa);
CREATE INDEX IF NOT EXISTS idx_vagas_cand ON vagas(candidatada_em);
"""


def agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


# Colunas acrescentadas depois da 1.ª versão (migração automática)
COLUNAS_NOVAS = {
    "match_regras": "INTEGER",
    "ia_resumo": "TEXT",
    "ia_detalhes": "TEXT",
    "carta": "TEXT",
}


def ligar(caminho: str) -> sqlite3.Connection:
    con = sqlite3.connect(caminho)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(ESQUEMA)
    existentes = {r["name"] for r in con.execute("PRAGMA table_info(vagas)")}
    for nome, tipo in COLUNAS_NOVAS.items():
        if nome not in existentes:
            con.execute(f"ALTER TABLE vagas ADD COLUMN {nome} {tipo}")
    return con


def guardar_ia(con, vid: int, avaliacao: dict) -> None:
    """Guarda a avaliação do Claude; a nota da IA passa a ser o match principal."""
    detalhes = {"pontos_fortes": avaliacao.get("pontos_fortes", []),
                "lacunas": avaliacao.get("lacunas", [])}
    con.execute("""UPDATE vagas SET match=?, ia_resumo=?, ia_detalhes=? WHERE id=?""",
                (avaliacao["match"], avaliacao.get("resumo", ""),
                 json.dumps(detalhes, ensure_ascii=False), vid))


# --------------------------------------------------------------------------- #
def registar_vaga(con, v: dict, match: int, motivos: list[str], modelo: str,
                  dias_republicacao: int = 7) -> tuple[int, str]:
    """Insere ou atualiza uma vaga vinda do radar.

    Devolve (id, estado) com estado em:
      'nova'         – nunca vista
      'vista'        – já conhecida (mesma fonte/id)
      'duplicada'    – mesma vaga noutra fonte, dentro da janela de republicação
      'republicada'  – reapareceu depois de `dias_republicacao` dias / com nova data
    """
    hoje = date.today().isoformat()
    ts = agora()
    impressao = impressao_digital(v.get("empresa", ""), v["titulo"])

    ref = con.execute("SELECT vaga_id FROM referencias WHERE fonte=? AND id_externo=?",
                      (v["fonte"], v["id_externo"])).fetchone()
    linha = None
    if ref:
        linha = con.execute("SELECT * FROM vagas WHERE id=?", (ref["vaga_id"],)).fetchone()
    if linha is None:
        linha = con.execute("SELECT * FROM vagas WHERE impressao=?", (impressao,)).fetchone()

    if linha is None:
        cur = con.execute(
            """INSERT INTO vagas (impressao, titulo, empresa, local, modelo, url, fonte,
               descricao, tags, publicada_em, primeira_vez, ultima_vez, match, match_regras,
               motivos, atualizada_em) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (impressao, v["titulo"], v.get("empresa", ""), v.get("local", ""), modelo,
             v["url"], v["fonte"], v.get("descricao", "")[:20000],
             json.dumps(v.get("tags") or [], ensure_ascii=False), v.get("publicada_em"),
             hoje, hoje, match, match, json.dumps(motivos, ensure_ascii=False), ts))
        vid = cur.lastrowid
        con.execute("INSERT OR IGNORE INTO referencias VALUES (?,?,?,?)",
                    (v["fonte"], v["id_externo"], vid, v["url"]))
        return vid, "nova"

    vid = linha["id"]
    estado = "vista" if ref else "duplicada"
    ultima = date.fromisoformat(linha["ultima_vez"])
    nova_data = v.get("publicada_em")
    data_antiga = linha["publicada_em"]
    if (date.today() - ultima).days >= dias_republicacao:
        estado = "republicada"
    elif nova_data and data_antiga and nova_data > data_antiga and (
            date.fromisoformat(nova_data) - date.fromisoformat(data_antiga)).days >= dias_republicacao:
        estado = "republicada"

    con.execute(
        """UPDATE vagas SET ultima_vez=?, vezes_vista=vezes_vista+?,
           match=CASE WHEN ia_resumo IS NULL THEN ? ELSE match END, match_regras=?, motivos=?,
           publicada_em=COALESCE(?, publicada_em),
           republicada_em=CASE WHEN ?='republicada' THEN ? ELSE republicada_em END
           WHERE id=?""",
        (hoje, 0 if linha["ultima_vez"] == hoje else 1, match, match,
         json.dumps(motivos, ensure_ascii=False), nova_data, estado, hoje, vid))
    con.execute("INSERT OR IGNORE INTO referencias VALUES (?,?,?,?)",
                (v["fonte"], v["id_externo"], vid, v["url"]))
    return vid, estado


def mudar_etapa(con, vid: int, etapa: str, data: str | None = None,
                com_retorno: bool | None = None, nota: str = "") -> None:
    etapa = E.validar(etapa)
    linha = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
    if linha is None:
        raise KeyError(f"Vaga {vid} não existe")
    data = data or date.today().isoformat()
    date.fromisoformat(data)  # valida formato

    candidatada_em = linha["candidatada_em"]
    retorno = linha["retorno"]
    etapa_max = linha["etapa_max"]
    if etapa not in E.CANDIDATADA:
        # voltar a "Nova", "A candidatar" ou "Descartada" anula a candidatura
        candidatada_em, retorno, etapa_max = None, 0, E.POSICAO[etapa]
    elif not candidatada_em:
        candidatada_em = data
    if etapa in E.EM_ANDAMENTO:
        retorno = 1
    if etapa == "encerrada":
        # Encerrada com resposta (ex.: recusa) conta como retorno; passe
        # com_retorno=False quando a empresa nunca respondeu.
        retorno = 1 if (linha["etapa_max"] >= 3 or com_retorno is not False) else 0
    etapa_max = max(etapa_max, E.POSICAO[etapa] if etapa != "encerrada" else 0)

    con.execute("""UPDATE vagas SET etapa=?, etapa_max=?, candidatada_em=?, retorno=?,
                   atualizada_em=? WHERE id=?""",
                (etapa, etapa_max, candidatada_em, retorno, agora(), vid))
    con.execute("INSERT INTO historico (vaga_id, etapa, data, nota) VALUES (?,?,?,?)",
                (vid, etapa, data, nota))


def candidatar(con, vid: int) -> bool:
    """Regista que te candidataste hoje. Devolve False se já estava candidatada."""
    linha = con.execute("SELECT etapa FROM vagas WHERE id=?", (vid,)).fetchone()
    if linha is None:
        raise KeyError(f"Vaga {vid} não existe")
    if linha["etapa"] in E.CANDIDATADA:
        return False
    mudar_etapa(con, vid, "aguardando_retorno", nota="marcada como enviada no dashboard")
    return True


def adicionar_manual(con, titulo: str, empresa: str, url: str, local: str = "",
                     modelo: str = "desconhecido", descricao: str = "") -> tuple[int, bool]:
    """Adiciona vaga encontrada à mão (ex.: LinkedIn). Devolve (id, já_existia)."""
    impressao = impressao_digital(empresa, titulo)
    linha = con.execute("SELECT id FROM vagas WHERE impressao=?", (impressao,)).fetchone()
    if linha:
        return linha["id"], True
    hoje = date.today().isoformat()
    cur = con.execute(
        """INSERT INTO vagas (impressao, titulo, empresa, local, modelo, url, fonte, descricao,
           primeira_vez, ultima_vez, atualizada_em) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (impressao, titulo, empresa, local, modelo, url, "manual", descricao, hoje, hoje, agora()))
    con.execute("INSERT OR IGNORE INTO referencias VALUES (?,?,?,?)",
                ("manual", url or impressao, cur.lastrowid, url))
    return cur.lastrowid, False


def procurar(con, consulta: str) -> list[sqlite3.Row]:
    """Encontra vagas por URL exato ou por empresa/título (para 'já me candidatei?')."""
    consulta = consulta.strip()
    linhas = con.execute(
        """SELECT DISTINCT v.* FROM vagas v LEFT JOIN referencias r ON r.vaga_id=v.id
           WHERE v.url=? OR r.url=?""", (consulta, consulta)).fetchall()
    if linhas:
        return linhas
    from .texto import normalizar
    termos = normalizar(consulta).split()
    if not termos:
        return []
    todas = con.execute("SELECT * FROM vagas").fetchall()
    return [l for l in todas
            if all(t in normalizar(f"{l['empresa']} {l['titulo']}") for t in termos)]


def apagar_antigas(con, dias: int) -> int:
    """Remove vagas 'nova'/'descartada' não vistas há mais de `dias` dias."""
    limite = (date.today() - timedelta(days=dias)).isoformat()
    cur = con.execute("DELETE FROM vagas WHERE etapa IN ('nova','descartada') AND ultima_vez < ?",
                      (limite,))
    return cur.rowcount
