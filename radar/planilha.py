"""Exportar/importar a 'planilha' de vagas em CSV (abre no Excel/Sheets/Numbers)."""
from __future__ import annotations

import csv
import io

from . import db, etapas as E

COLUNAS = ["id", "match", "titulo", "empresa", "local", "modelo", "fonte", "url",
           "etapa", "candidatada_em", "retorno", "notas", "primeira_vez", "ultima_vez",
           "republicada_em", "publicada_em"]
EDITAVEIS = {"etapa", "candidatada_em", "retorno", "notas"}


def exportar(con, destino, so_processos: bool = False) -> int:
    sql = f"SELECT {', '.join(COLUNAS)} FROM vagas"
    if so_processos:
        sql += " WHERE etapa NOT IN ('nova','descartada')"
    linhas = con.execute(sql + " ORDER BY COALESCE(candidatada_em, primeira_vez) DESC").fetchall()
    w = csv.writer(destino)
    w.writerow(COLUNAS)
    for l in linhas:
        w.writerow([l[c] if l[c] is not None else "" for c in COLUNAS])
    return len(linhas)


def exportar_texto(con, so_processos: bool = False) -> str:
    buf = io.StringIO()
    exportar(con, buf, so_processos)
    return buf.getvalue()


def importar(con, origem) -> tuple[int, list[str]]:
    """Aplica alterações das colunas editáveis (etapa, data, retorno, notas)."""
    alteradas, erros = 0, []
    for n, linha in enumerate(csv.DictReader(origem), start=2):
        try:
            vid = int(linha["id"])
            atual = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
            if atual is None:
                erros.append(f"linha {n}: vaga {vid} não existe")
                continue
            mudou = False
            etapa = (linha.get("etapa") or "").strip()
            if etapa and etapa != atual["etapa"]:
                db.mudar_etapa(con, vid, E.validar(etapa),
                               data=(linha.get("candidatada_em") or None),
                               nota="importado da planilha")
                mudou = True
            data_cand = (linha.get("candidatada_em") or "").strip() or None
            if data_cand and data_cand != atual["candidatada_em"]:
                con.execute("UPDATE vagas SET candidatada_em=? WHERE id=?", (data_cand, vid))
                mudou = True
            notas = linha.get("notas")
            if notas is not None and notas != atual["notas"]:
                con.execute("UPDATE vagas SET notas=? WHERE id=?", (notas, vid))
                mudou = True
            if linha.get("retorno", "") in ("0", "1") and int(linha["retorno"]) != atual["retorno"]:
                con.execute("UPDATE vagas SET retorno=? WHERE id=?", (int(linha["retorno"]), vid))
                mudou = True
            alteradas += mudou
        except (ValueError, KeyError) as exc:
            erros.append(f"linha {n}: {exc}")
    con.commit()
    return alteradas, erros
