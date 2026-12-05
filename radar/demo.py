"""Dados fictícios para experimentar o dashboard sem esperar por candidaturas reais."""
from __future__ import annotations

import random
from datetime import date, timedelta

from . import db, match

EMPRESAS = ["Nébula Pay", "Lumen Saúde", "Atlas Logística", "Orbita Labs", "Pomar Bank",
            "Trilho Mobilidade", "Faro Analytics", "Cais Software", "Vela Seguros",
            "Brisa Energia", "Quintal Commerce", "Ponte Educação", "Rumo Viagens",
            "Mosaico Media", "Farol Cloud", "Sintra Games", "Tejo Fintech", "Douro Foods"]
CARGOS = ["Senior Product Designer", "Product Designer Sênior", "Staff Product Designer",
          "Lead Product Designer", "UX Designer Sênior", "Product Design Lead",
          "Senior UX/UI Designer", "Principal Product Designer", "Product Designer (Design System)"]
PREFIXOS = ["Alfa", "Cobalto", "Granito", "Lince", "Areia", "Coral", "Norte", "Prisma"]
SUFIXOS = ["Tech", "Digital", "Studio", "Health", "Capital", "Labs", "Systems", "Group"]
LOCAIS = ["Remoto — Brasil", "Lisboa, Portugal", "Porto, Portugal", "Worldwide",
          "São Paulo, SP", "Europe (remote)", "Remoto"]
MODELOS = ["remoto", "remoto", "remoto", "hibrido", "presencial"]
DESCR = ("Procuramos uma pessoa {cargo} para liderar a experiência do produto. "
         "Trabalharás com Figma, design system, UX research e prototipagem, "
         "em contexto B2B/SaaS. Acessibilidade é prioridade.")


def popular(con, cfg, seed: int = 7) -> int:
    rnd = random.Random(seed)
    hoje = date.today()
    inicio_mes = hoje.replace(day=1)
    mes_passado = (inicio_mes - timedelta(days=1)).replace(day=1)
    criadas = 0
    destino = (["aguardando_retorno"] * 18 + ["em_triagem"] * 2 + ["testes"] * 2 +
               ["entrevista"] + ["encerrada"] * 6 + ["encerrada_sem"] * 2 +
               ["a_candidatar"] * 2 + ["nova"] * 14 + ["descartada"] * 3)
    for i, alvo in enumerate(destino):
        cargo = rnd.choice(CARGOS)
        v = {"fonte": rnd.choice(["remotive", "gupy", "himalayas", "manual"]),
             "id_externo": f"demo-{i}", "titulo": cargo,
             "empresa": EMPRESAS[i % len(EMPRESAS)] if i < len(EMPRESAS)
             else f"{PREFIXOS[i % 8]} {SUFIXOS[(i // 8) % 8]}",
             "local": rnd.choice(LOCAIS), "modelo": rnd.choice(MODELOS),
             "url": f"https://exemplo.invalid/vaga/{i}",
             "descricao": DESCR.format(cargo=cargo.lower()), "tags": ["design"],
             "publicada_em": hoje.isoformat()}
        pontos, motivos = match.calcular(v, cfg["perfil"])
        vid, _ = db.registar_vaga(con, v, pontos, motivos, match.detetar_modelo(v))
        criadas += 1
        if alvo in ("nova",):
            continue
        # 80% das candidaturas este mês, o resto no mês anterior
        if rnd.random() < 0.8:
            dia = inicio_mes + timedelta(days=rnd.randint(0, max(0, (hoje - inicio_mes).days)))
        else:
            dia = mes_passado + timedelta(days=rnd.randint(0, 27))
        if alvo in ("a_candidatar", "descartada"):
            db.mudar_etapa(con, vid, alvo)
            continue
        db.mudar_etapa(con, vid, "aguardando_retorno", data=dia.isoformat())
        if alvo == "aguardando_retorno":
            continue
        if alvo == "encerrada_sem":
            db.mudar_etapa(con, vid, "encerrada", com_retorno=False, data=dia.isoformat())
            continue
        percurso = {"em_triagem": ["em_triagem"], "testes": ["em_triagem", "testes"],
                    "entrevista": ["em_triagem", "testes", "entrevista"],
                    "encerrada": ["em_triagem", "encerrada"] if rnd.random() < .5 else ["encerrada"]}
        for e in percurso[alvo]:
            db.mudar_etapa(con, vid, e, data=min(hoje, dia + timedelta(days=3)).isoformat())
    con.execute("INSERT INTO execucoes (inicio, fim, recolhidas, novas) VALUES (?,?,?,?)",
                (db.agora(), db.agora(), criadas, 14))
    con.commit()
    return criadas
