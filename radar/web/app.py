"""Dashboard web (Flask) ligado à base de dados do radar."""
from __future__ import annotations

import json
from datetime import date

from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, url_for)

from .. import db, estatisticas, etapas as E, ia, planilha
from ..match import ROTULO_MODELO

ORDENACAO = {
    "match": "match DESC, primeira_vez DESC",
    "recentes": "primeira_vez DESC, match DESC",
    "atualizadas": "atualizada_em DESC",
    "empresa": "empresa COLLATE NOCASE, titulo",
}


def criar_app(cfg: dict) -> Flask:
    app = Flask(__name__)
    app.secret_key = "radar-de-vagas-local"
    app.config["RADAR"] = cfg

    def con():
        if "con" not in g:
            g.con = db.ligar(cfg["dados"]["base_dados"])
        return g.con

    @app.teardown_appcontext
    def fechar(_exc):
        c = g.pop("con", None)
        if c is not None:
            c.close()

    @app.context_processor
    def globais():
        return {"perfil": cfg["perfil"], "ROTULO": E.ROTULO, "FUNIL": E.FUNIL,
                "ROTULO_MODELO": ROTULO_MODELO, "json": json}

    @app.template_filter("data")
    def _data(valor):
        if not valor:
            return "—"
        a, m, d = valor[:10].split("-")
        hora = f" {valor[11:16]}" if len(valor) > 10 else ""
        return f"{d}/{m}/{a}{hora}"

    @app.get("/")
    def visao_geral():
        meses = estatisticas.meses_disponiveis(con())
        mes = request.args.get("mes") or date.today().strftime("%Y-%m")
        if mes not in meses:
            mes = meses[0]
        r = estatisticas.resumo(con(), mes)
        processos = con().execute(
            "SELECT * FROM vagas WHERE etapa NOT IN ('nova','descartada') "
            "ORDER BY COALESCE(candidatada_em,'9999') DESC, atualizada_em DESC").fetchall()
        return render_template("visao_geral.html", r=r, meses=meses,
                               nome_mes=estatisticas.nome_mes, processos=processos,
                               hoje=date.today().isoformat(), pagina="visao")

    @app.get("/candidaturas")
    def candidaturas():
        filtro = request.args.get("filtro", "todas")
        if filtro not in estatisticas.FILTROS_CANDIDATURAS:
            filtro = "todas"
        meses = estatisticas.meses_disponiveis(con())
        mes = request.args.get("mes") or estatisticas.TODOS
        if mes not in meses:
            mes = estatisticas.TODOS
        r = estatisticas.candidaturas(con(), filtro, mes,
                                      cfg.get("candidaturas", {}).get("dias_follow_up", 14))
        return render_template("candidaturas.html", r=r, meses=meses,
                               nome_mes=estatisticas.nome_mes,
                               filtros=estatisticas.FILTROS_CANDIDATURAS,
                               hoje=date.today().isoformat(), pagina="candidaturas")

    @app.post("/vaga/<int:vid>/resposta")
    def resposta(vid):
        """Botões rápidos da página Candidaturas."""
        tipo = request.form.get("tipo")
        acoes = {"avancou": ("em_triagem", None), "recusa": ("encerrada", True),
                 "sem_resposta": ("encerrada", False)}
        if tipo not in acoes:
            abort(400)
        etapa, com_retorno = acoes[tipo]
        try:
            db.mudar_etapa(con(), vid, etapa, com_retorno=com_retorno,
                           nota={"avancou": "respondeu: avançou", "recusa": "respondeu: recusa",
                                 "sem_resposta": "encerrada sem resposta"}[tipo])
        except KeyError:
            abort(404)
        con().commit()
        flash(f"Vaga #{vid} atualizada: {E.ROTULO[etapa]}"
              + (" (sem resposta)" if com_retorno is False else ""))
        return redirect(request.form.get("voltar") or url_for("candidaturas"))

    @app.get("/vagas")
    def vagas():
        q = request.args.get("q", "").strip()
        etapa = request.args.get("etapa", "nova")
        minimo = request.args.get("min", type=int,
                                  default=cfg["perfil"]["match_minimo"] if etapa == "nova" else 0)
        modelo = request.args.get("modelo", "")
        ordem = request.args.get("ordem", "match")
        sql, args = "SELECT * FROM vagas WHERE match >= ?", [minimo]
        if etapa != "todas":
            sql += " AND etapa = ?"
            args.append(etapa)
        if modelo:
            sql += " AND modelo = ?"
            args.append(modelo)
        if q:
            sql += " AND (titulo LIKE ? OR empresa LIKE ? OR local LIKE ?)"
            args += [f"%{q}%"] * 3
        sql += f" ORDER BY {ORDENACAO.get(ordem, ORDENACAO['match'])} LIMIT 300"
        linhas = con().execute(sql, args).fetchall()
        contagens = dict(con().execute("SELECT etapa, COUNT(*) FROM vagas GROUP BY etapa"))
        return render_template("vagas.html", vagas=linhas, q=q, etapa=etapa, minimo=minimo,
                               modelo=modelo, ordem=ordem, contagens=contagens,
                               hoje=date.today().isoformat(), pagina="vagas")

    @app.get("/vaga/<int:vid>")
    def vaga(vid):
        v = con().execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
        if v is None:
            abort(404)
        hist = con().execute("SELECT * FROM historico WHERE vaga_id=? ORDER BY id DESC",
                             (vid,)).fetchall()
        refs = con().execute("SELECT * FROM referencias WHERE vaga_id=?", (vid,)).fetchall()
        return render_template("vaga.html", v=v, hist=hist, refs=refs,
                               hoje=date.today().isoformat(), pagina="vagas")

    @app.post("/vaga/<int:vid>/etapa")
    def mudar_etapa(vid):
        etapa = request.form["etapa"]
        com_retorno = None
        if etapa == "encerrada_sem_retorno":
            etapa, com_retorno = "encerrada", False
        try:
            db.mudar_etapa(con(), vid, etapa, data=request.form.get("data") or None,
                           com_retorno=com_retorno, nota=request.form.get("nota", ""))
            con().commit()
            flash(f"Vaga #{vid} → {E.ROTULO[etapa]}")
        except (ValueError, KeyError) as exc:
            flash(str(exc), "erro")
        return redirect(request.form.get("voltar") or url_for("vaga", vid=vid))

    @app.post("/api/vaga/<int:vid>/candidatar")
    def candidatar(vid):
        """Chamado pelo botão "Candidatar-me": o anúncio abre noutro separador e
        a vaga fica registada como candidatura de hoje."""
        try:
            novo = db.candidatar(con(), vid)
        except KeyError:
            abort(404)
        con().commit()
        etapa = con().execute("SELECT etapa FROM vagas WHERE id=?", (vid,)).fetchone()[0]
        return jsonify({"novo": novo, "etapa": etapa, "rotulo": E.ROTULO[etapa]})

    @app.post("/vaga/<int:vid>/carta")
    def carta(vid):
        v = con().execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
        if v is None:
            abort(404)
        try:
            texto = ia.para_cartas(cfg).gerar_carta(dict(v))
        except RuntimeError as exc:
            flash(f"Não foi possível gerar a carta: {exc}", "erro")
            return redirect(url_for("vaga", vid=vid))
        con().execute("UPDATE vagas SET carta=?, atualizada_em=? WHERE id=?",
                      (texto, db.agora(), vid))
        con().commit()
        flash("Carta de apresentação gerada. Revê-a antes de enviar.")
        return redirect(url_for("vaga", vid=vid) + "#carta")

    @app.post("/vaga/<int:vid>/notas")
    def notas(vid):
        con().execute("UPDATE vagas SET notas=?, atualizada_em=? WHERE id=?",
                      (request.form.get("notas", ""), db.agora(), vid))
        con().commit()
        flash("Notas guardadas")
        return redirect(url_for("vaga", vid=vid))

    @app.post("/adicionar")
    def adicionar():
        f = request.form
        if not f.get("titulo") or not f.get("empresa"):
            flash("Título e empresa são obrigatórios", "erro")
            return redirect(url_for("vagas"))
        vid, existia = db.adicionar_manual(con(), f["titulo"], f["empresa"], f.get("url", ""),
                                           f.get("local", ""), f.get("modelo") or "desconhecido")
        if not existia and f.get("etapa"):
            db.mudar_etapa(con(), vid, f["etapa"], data=f.get("data") or None)
        con().commit()
        flash("Esta vaga já estava registada!" if existia else "Vaga adicionada",
              "erro" if existia else "ok")
        return redirect(url_for("vaga", vid=vid))

    @app.get("/verificar")
    def verificar():
        q = request.args.get("q", "")
        res = db.procurar(con(), q) if q else []
        return render_template("verificar.html", q=q, res=res, pagina="vagas")

    @app.get("/planilha.csv")
    def exportar():
        texto = planilha.exportar_texto(con(), so_processos=request.args.get("tudo") != "1")
        return Response("﻿" + texto, mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=radar-vagas.csv"})

    return app
