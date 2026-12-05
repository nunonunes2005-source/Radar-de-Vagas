"""Números do painel 'Visão geral'."""
from __future__ import annotations

from datetime import date

from . import etapas as E

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
         "agosto", "setembro", "outubro", "novembro", "dezembro"]
MESES_CURTOS = ["Jan", "Fev", "Mar", "Abr", "Mai", "Jun", "Jul", "Ago", "Set",
                "Out", "Nov", "Dez"]
TODOS = "todos"


def nome_mes(mes: str) -> str:
    if mes == TODOS:
        return "Todo o período"
    a, m = map(int, mes.split("-"))
    return f"{MESES[m - 1]} de {a}"


def _mes_anterior(a: int, m: int, n: int) -> tuple[int, int]:
    total = a * 12 + (m - 1) - n
    return total // 12, total % 12 + 1


def meses_disponiveis(con) -> list[str]:
    hoje = date.today().strftime("%Y-%m")
    meses = {r[0] for r in con.execute(
        "SELECT DISTINCT substr(candidatada_em,1,7) FROM vagas WHERE candidatada_em IS NOT NULL")}
    meses.add(hoje)
    return sorted(meses, reverse=True) + [TODOS]


def resumo(con, mes: str) -> dict:
    cand = [dict(r) for r in con.execute(
        f"SELECT * FROM vagas WHERE etapa IN ({','.join('?' * len(E.CANDIDATADA))})",
        tuple(E.CANDIDATADA))]
    sem_data = sum(1 for c in cand if not c["candidatada_em"])
    if mes == TODOS:
        do_mes = cand
    else:
        do_mes = [c for c in cand if (c["candidatada_em"] or "").startswith(mes)]

    total = len(do_mes)
    com_retorno = sum(c["retorno"] for c in do_mes)
    avancaram = sum(1 for c in do_mes if c["etapa_max"] >= E.POSICAO_AVANCOU)
    andamento = sum(1 for c in do_mes if c["etapa"] in E.EM_ANDAMENTO)

    # Etapa atual: candidaturas do mês + vagas marcadas "a candidatar" (sem data)
    contagem = {e: 0 for e in E.FUNIL}
    for c in do_mes:
        contagem[c["etapa"]] += 1
    contagem["a_candidatar"] = con.execute(
        "SELECT COUNT(*) FROM vagas WHERE etapa='a_candidatar'").fetchone()[0]
    maior = max(contagem.values()) or 1
    etapas = [{"codigo": e, "rotulo": E.ROTULO[e], "n": contagem[e],
               "pct": round(100 * contagem[e] / maior)} for e in E.FUNIL]

    # Volume por mês (6 meses até ao mês escolhido)
    ref = date.today() if mes == TODOS else date(*map(int, mes.split("-")), 1)
    volume = []
    for n in range(5, -1, -1):
        a, m = _mes_anterior(ref.year, ref.month, n)
        chave = f"{a:04d}-{m:02d}"
        doc = [c for c in cand if (c["candidatada_em"] or "").startswith(chave)]
        volume.append({"mes": chave, "rotulo": MESES_CURTOS[m - 1],
                       "candidaturas": len(doc), "retorno": sum(c["retorno"] for c in doc),
                       "atual": chave == mes})
    while volume and volume[0]["candidaturas"] == 0 and len(volume) > 2:
        volume.pop(0)  # não mostrar meses vazios antes da primeira candidatura
    topo = max([v["candidaturas"] for v in volume] + [1])
    for v in volume:
        v["h_cand"] = round(100 * v["candidaturas"] / topo)
        v["h_ret"] = round(100 * v["retorno"] / topo)

    destaque = sorted((c for c in do_mes if c["etapa"] in E.EM_ANDAMENTO),
                      key=lambda c: (-E.POSICAO[c["etapa"]], c["atualizada_em"]))[:5]
    for c in destaque:
        c["rotulo_etapa"] = E.ROTULO[c["etapa"]]

    radar = con.execute(
        "SELECT COUNT(*) FROM vagas WHERE etapa='nova' AND primeira_vez=?",
        (date.today().isoformat(),)).fetchone()[0]
    ultima = con.execute("SELECT fim FROM execucoes WHERE fim IS NOT NULL "
                         "ORDER BY id DESC LIMIT 1").fetchone()

    return {
        "mes": mes, "nome_mes": nome_mes(mes),
        "kpis": {"candidaturas": total, "com_retorno": com_retorno,
                 "pct_retorno": round(100 * com_retorno / total) if total else 0,
                 "avancaram": avancaram, "andamento": andamento},
        "etapas": etapas, "volume": volume, "destaque": destaque,
        "sem_data": sem_data, "novas_hoje": radar,
        "sincronizado": ultima["fim"] if ultima else None,
    }


# --------------------------------------------------------------------------- #
FILTROS_CANDIDATURAS = {
    "todas": "Todas",
    "com_resposta": "Com resposta",
    "sem_resposta": "Sem resposta",
    "follow_up": "Fazer follow-up",
}


def candidaturas(con, filtro: str = "todas", mes: str = TODOS, dias_follow_up: int = 14) -> dict:
    """Vagas a que te candidataste, com estado da resposta e dias de espera."""
    hoje = date.today()
    marcadores = ",".join("?" * len(E.CANDIDATADA))
    linhas = [dict(r) for r in con.execute(
        f"""SELECT v.*,
                   (SELECT MIN(h.data) FROM historico h WHERE h.vaga_id = v.id
                     AND h.etapa IN ('em_triagem','testes','entrevista','proposta','encerrada')
                   ) AS resposta_em
            FROM vagas v WHERE v.etapa IN ({marcadores})
            ORDER BY COALESCE(v.candidatada_em, '0000') DESC, v.atualizada_em DESC""",
        tuple(E.CANDIDATADA))]
    if mes != TODOS:
        linhas = [l for l in linhas if (l["candidatada_em"] or "").startswith(mes)]

    for l in linhas:
        enviada = date.fromisoformat(l["candidatada_em"]) if l["candidatada_em"] else None
        l["dias"] = (hoje - enviada).days if enviada else None
        if not l["retorno"]:
            l["resposta_em"] = None
        l["dias_resposta"] = ((date.fromisoformat(l["resposta_em"]) - enviada).days
                              if l["resposta_em"] and enviada else None)
        # à espera: candidatura enviada e ainda sem resposta nem encerramento
        l["a_aguardar"] = l["etapa"] == "aguardando_retorno"
        l["follow_up"] = l["a_aguardar"] and l["dias"] is not None and l["dias"] >= dias_follow_up
        l["rotulo_etapa"] = E.ROTULO[l["etapa"]]

    total = len(linhas)
    com = [l for l in linhas if l["retorno"]]
    tempos = [l["dias_resposta"] for l in com if l["dias_resposta"] is not None]
    resumo = {
        "enviadas": total,
        "com_resposta": len(com),
        "pct_resposta": round(100 * len(com) / total) if total else 0,
        "a_aguardar": sum(l["a_aguardar"] for l in linhas),
        "follow_up": sum(l["follow_up"] for l in linhas),
        "sem_resposta_encerradas": sum(1 for l in linhas
                                       if l["etapa"] == "encerrada" and not l["retorno"]),
        "dias_medio_resposta": round(sum(tempos) / len(tempos)) if tempos else None,
    }
    filtros = {
        "com_resposta": lambda l: bool(l["retorno"]),
        "sem_resposta": lambda l: not l["retorno"],
        "follow_up": lambda l: l["follow_up"],
    }
    if filtro in filtros:
        linhas = [l for l in linhas if filtros[filtro](l)]
    return {"linhas": linhas, "resumo": resumo, "filtro": filtro, "mes": mes,
            "nome_mes": nome_mes(mes), "dias_follow_up": dias_follow_up}
