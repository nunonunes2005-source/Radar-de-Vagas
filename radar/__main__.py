"""Linha de comandos do Radar de Vagas.  Uso: python -m radar <comando> [opções]"""
from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config, db, etapas as E, planilha
from .match import ROTULO_MODELO

RAIZ = Path(__file__).resolve().parent.parent


def _con(cfg):
    return db.ligar(cfg["dados"]["base_dados"])


def cmd_iniciar(args, cfg):
    destino = Path(args.config)
    if destino.exists():
        print(f"{destino} já existe — edita-o com o teu perfil.")
        return
    shutil.copy(RAIZ / "config.exemplo.yaml", destino)
    print(f"Criado {destino}. Edita o perfil (cargos, competências, exclusões) e corre:\n"
          f"  python -m radar executar")


def cmd_executar(args, cfg):
    from .radar import executar
    if args.json:
        cfg["pesquisa"]["ficheiros_json"] += args.json
    if args.so_json:
        cfg["pesquisa"]["fontes"] = {}
        cfg["pesquisa"]["rss"] = []
    if args.silencioso:
        # os avisos das fontes podem conter URLs privados (ex.: feeds RSS com token)
        logging.getLogger("radar").setLevel(logging.ERROR)
    r = executar(cfg, enviar_email=not args.sem_email)
    if args.silencioso:
        print(f"Analisadas {r['recolhidas']} · novas {len(r['novas'])} · "
              f"republicadas {len(r['republicadas'])} · avaliadas pelo Claude {r['avaliadas_ia']}"
              + (" · fontes com erro: " + ", ".join(
                  n if ":" not in n else n.split(":")[0] for n in r["erros"]) if r["erros"] else ""))
        return
    print(f"\nAnalisadas {r['recolhidas']} · novas com match {len(r['novas'])} · "
          f"republicadas {len(r['republicadas'])} · já candidatado {len(r['ja_candidatado'])}"
          + (f" · avaliadas pelo Claude {r['avaliadas_ia']}" if r["avaliadas_ia"] else ""))
    for v in r["novas"][:15]:
        print(f"  {v['match']:>3}%  #{v['id']:<5} {v['titulo'][:55]:<55} {v['empresa'][:25]:<25} "
              f"{ROTULO_MODELO[v['modelo']]}")
    for v in r["ja_candidatado"]:
        print(f"  ⚠ já te candidataste: #{v['id']} {v['titulo']} — {v['empresa']}")
    li = r.get("candidaturas_linkedin") or {}
    if li.get("enviadas") or li.get("encerradas"):
        print(f"LinkedIn: {len(li['enviadas'])} candidaturas registadas · "
              f"{len(li['encerradas'])} encerradas (recusa)")
    if r["erros"]:
        print("Fontes com erro: " + ", ".join(r["erros"]))
    print(f"Relatório: {r['relatorio']}")


def cmd_vagas(args, cfg):
    con = _con(cfg)
    sql, p = "SELECT * FROM vagas WHERE match >= ?", [args.min]
    if args.etapa != "todas":
        sql += " AND etapa = ?"
        p.append(E.validar(args.etapa))
    for v in con.execute(sql + " ORDER BY match DESC, primeira_vez DESC LIMIT ?", p + [args.limite]):
        print(f"#{v['id']:<5} {v['match']:>3}%  {E.ROTULO[v['etapa']]:<20} {v['titulo'][:50]:<50} "
              f"{v['empresa'][:22]:<22} {v['url']}")


def cmd_candidaturas(args, cfg):
    from . import estatisticas
    r = estatisticas.candidaturas(_con(cfg), args.filtro)
    t = r["resumo"]
    media = f" · resposta em {t['dias_medio_resposta']} dias, em média" if t["dias_medio_resposta"] is not None else ""
    print(f"Enviadas {t['enviadas']} · com resposta {t['com_resposta']} ({t['pct_resposta']}%){media} · "
          f"à espera {t['a_aguardar']} · follow-up {t['follow_up']}")
    for l in r["linhas"]:
        resp = "sim" if l["retorno"] else ("não (encerrada)" if l["etapa"] == "encerrada" else "ainda não")
        alerta = "  ⚠ follow-up" if l["follow_up"] else ""
        dias = f"{l['dias']}d" if l["dias"] is not None else "—"
        print(f"#{l['id']:<5} {(l['candidatada_em'] or '—'):<10} {dias:>5}  {l['rotulo_etapa']:<20} "
              f"resposta: {resp:<16} {l['titulo'][:40]:<40} {l['empresa'][:22]}{alerta}")


def cmd_etapa(args, cfg):
    con = _con(cfg)
    db.mudar_etapa(con, args.id, args.etapa, data=args.data,
                   com_retorno=False if args.sem_retorno else None, nota=args.nota or "")
    con.commit()
    v = con.execute("SELECT * FROM vagas WHERE id=?", (args.id,)).fetchone()
    print(f"#{v['id']} {v['titulo']} — {v['empresa']}: {E.ROTULO[v['etapa']]}")


def cmd_adicionar(args, cfg):
    con = _con(cfg)
    vid, existia = db.adicionar_manual(con, args.titulo, args.empresa, args.url or "",
                                       args.local or "", args.modelo)
    if existia:
        v = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
        print(f"Já existe: #{vid} ({E.ROTULO[v['etapa']]}, candidatura: {v['candidatada_em'] or '—'})")
        return
    if args.etapa:
        db.mudar_etapa(con, vid, args.etapa, data=args.data)
    con.commit()
    print(f"Adicionada #{vid}")


def cmd_verificar(args, cfg):
    res = db.procurar(_con(cfg), " ".join(args.consulta))
    if not res:
        print("Sem registo — ainda não te candidataste a esta vaga.")
    for v in res:
        estado = f"candidatura em {v['candidatada_em']}" if v["candidatada_em"] else "sem candidatura"
        rep = f", republicada em {v['republicada_em']}" if v["republicada_em"] else ""
        print(f"#{v['id']} {v['titulo']} — {v['empresa']}: {E.ROTULO[v['etapa']]} ({estado}{rep})")


def cmd_exportar(args, cfg):
    with open(args.ficheiro, "w", newline="", encoding="utf-8-sig") as f:
        n = planilha.exportar(_con(cfg), f, so_processos=not args.tudo)
    print(f"{n} linhas exportadas para {args.ficheiro}")


def cmd_importar(args, cfg):
    con = _con(cfg)
    with open(args.ficheiro, newline="", encoding="utf-8-sig") as f:
        n, erros = planilha.importar(con, f)
    print(f"{n} vagas atualizadas")
    for e in erros:
        print("  " + e)


def cmd_linkedin(args, cfg):
    """Mostra as vagas encontradas nos alertas do LinkedIn (sem gravar nada)."""
    from . import linkedin_email as L
    c = dict(cfg["pesquisa"].get("linkedin_email") or {})
    if args.dias:
        c["dias"] = args.dias
    if args.eml:
        vagas = [v for f in args.eml for v in L.vagas_da_mensagem(open(f, "rb").read(),
                                                                     c.get("pais") or "")]
    else:
        try:
            vagas = L.linkedin_email(c)
        except Exception as exc:  # noqa: BLE001 - mensagem clara para o utilizador
            print(f"Não consegui ler o e-mail: {exc}", file=sys.stderr)
            sys.exit(1)
    for v in vagas:
        print(f"{v['publicada_em'] or '—':10}  {v['titulo']} — {v['empresa'] or '?'} "
              f"· {v['local'] or '—'} ({v['modelo'] or '—'})\n            {v['url']}")
    print(f"{len(vagas)} vagas do LinkedIn encontradas."
          + ("" if c.get("ativo") or args.eml else
             "  (Para entrarem no radar, põe pesquisa.linkedin_email.ativo: true)"))


def cmd_candidaturas_linkedin(args, cfg):
    """Regista as candidaturas e recusas dos e-mails do LinkedIn."""
    from . import linkedin_candidaturas as LC
    c = dict(cfg["pesquisa"].get("linkedin_email") or {})
    if args.dias:
        c["dias_candidaturas"] = args.dias
    try:
        if args.eml:
            cands = [x for f in args.eml if (x := LC.candidatura_da_mensagem(open(f, "rb").read()))]
        else:
            cands = LC.ler(c)
    except Exception as exc:  # noqa: BLE001 - mensagem clara para o utilizador
        print(f"Não consegui ler o e-mail: {exc}", file=sys.stderr)
        sys.exit(1)
    for x in cands:
        tipo = "recusa  " if x["tipo"] == "recusada" else "enviada "
        print(f"{tipo} {x['candidatada_em'] or '—':10}  {x['titulo']} — {x['empresa'] or '?'}"
              f"  (e-mail de {x['recebido_em'] or '—'})")
    if args.simular:
        print(f"{len(cands)} e-mails de candidatura encontrados (simulação: nada foi gravado).")
        return
    con = _con(cfg)
    r = LC.aplicar(con, cands, cfg)
    con.commit()
    print(f"{len(cands)} e-mails · {len(r['enviadas'])} candidaturas registadas · "
          f"{len(r['encerradas'])} encerradas")


def cmd_dashboard(args, cfg):
    from .web.app import criar_app
    criar_app(cfg).run(host=args.host, port=args.porta, debug=args.debug)


def cmd_agendar(args, cfg):
    """Corre o radar todos os dias à hora configurada (deixa o processo a correr)."""
    from .radar import executar
    hora = args.hora or cfg["agendamento"]["hora"]
    h, m = map(int, hora.split(":"))
    print(f"Radar agendado para as {hora} todos os dias. Ctrl+C para parar.")
    while True:
        agora = datetime.now()
        proxima = agora.replace(hour=h, minute=m, second=0, microsecond=0)
        if proxima <= agora:
            proxima += timedelta(days=1)
        print(f"Próxima execução: {proxima:%d/%m %H:%M}")
        time.sleep((proxima - agora).total_seconds())
        try:
            r = executar(config.carregar(args.config))
            print(f"[{datetime.now():%H:%M}] {len(r['novas'])} novas · relatório {r['relatorio']}")
        except Exception as exc:  # noqa: BLE001 - nunca parar o agendador
            logging.exception("Execução falhou: %s", exc)


def cmd_demo(args, cfg):
    """Gera dados fictícios para explorar o dashboard."""
    from .demo import popular
    n = popular(_con(cfg), cfg)
    print(f"{n} vagas de demonstração criadas em {cfg['dados']['base_dados']}.\n"
          f"Abre o dashboard: python -m radar dashboard")


def main(argv=None):
    p = argparse.ArgumentParser(prog="radar", description="Radar de Vagas")
    p.add_argument("-c", "--config", default="config.yaml", help="ficheiro de configuração")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("iniciar", help="cria config.yaml a partir do exemplo").set_defaults(f=cmd_iniciar)

    s = sub.add_parser("executar", help="procura vagas agora e gera o relatório")
    s.add_argument("--json", action="append", default=[], help="ficheiro JSON extra com vagas")
    s.add_argument("--so-json", action="store_true", help="usar só os ficheiros JSON (offline)")
    s.add_argument("--sem-email", action="store_true")
    s.add_argument("--silencioso", action="store_true",
                   help="mostra só totais (para registos públicos, ex.: GitHub Actions)")
    s.set_defaults(f=cmd_executar)

    s = sub.add_parser("vagas", help="lista vagas")
    s.add_argument("--etapa", default="nova", help="nova, a_candidatar, ..., todas")
    s.add_argument("--min", type=int, default=0)
    s.add_argument("--limite", type=int, default=30)
    s.set_defaults(f=cmd_vagas)

    s = sub.add_parser("candidaturas", help="relatório das candidaturas enviadas e respostas")
    s.add_argument("--filtro", default="todas",
                   choices=["todas", "com_resposta", "sem_resposta", "follow_up"])
    s.set_defaults(f=cmd_candidaturas)

    s = sub.add_parser("etapa", help="muda a etapa de uma vaga")
    s.add_argument("id", type=int)
    s.add_argument("etapa", help=", ".join(E.ROTULO))
    s.add_argument("--data", help="AAAA-MM-DD (por omissão hoje)")
    s.add_argument("--sem-retorno", action="store_true", help="encerrada sem resposta da empresa")
    s.add_argument("--nota")
    s.set_defaults(f=cmd_etapa)

    s = sub.add_parser("adicionar", help="regista uma vaga encontrada à mão")
    s.add_argument("--titulo", required=True)
    s.add_argument("--empresa", required=True)
    s.add_argument("--url")
    s.add_argument("--local")
    s.add_argument("--modelo", default="desconhecido", choices=list(ROTULO_MODELO))
    s.add_argument("--etapa", help="ex.: aguardando_retorno se já te candidataste")
    s.add_argument("--data")
    s.set_defaults(f=cmd_adicionar)

    s = sub.add_parser("verificar", help="já me candidatei a esta vaga?")
    s.add_argument("consulta", nargs="+", help="URL ou 'empresa cargo'")
    s.set_defaults(f=cmd_verificar)

    s = sub.add_parser("exportar", help="exporta a planilha (CSV)")
    s.add_argument("ficheiro", nargs="?", default="radar-vagas.csv")
    s.add_argument("--tudo", action="store_true", help="inclui vagas novas/descartadas")
    s.set_defaults(f=cmd_exportar)

    s = sub.add_parser("importar", help="aplica alterações feitas na planilha CSV")
    s.add_argument("ficheiro")
    s.set_defaults(f=cmd_importar)

    s = sub.add_parser("linkedin", help="testa a leitura dos alertas do LinkedIn no e-mail")
    s.add_argument("--dias", type=int, help="e-mails dos últimos N dias")
    s.add_argument("--eml", nargs="+", help="lê estes ficheiros .eml em vez do e-mail")
    s.set_defaults(f=cmd_linkedin)

    s = sub.add_parser("candidaturas-linkedin",
                       help="regista candidaturas e recusas a partir dos e-mails do LinkedIn")
    s.add_argument("--dias", type=int, help="e-mails dos últimos N dias (por defeito 30)")
    s.add_argument("--eml", nargs="+", help="lê estes ficheiros .eml em vez do e-mail")
    s.add_argument("--simular", action="store_true", help="só mostra, não grava")
    s.set_defaults(f=cmd_candidaturas_linkedin)

    s = sub.add_parser("dashboard", help="abre o site de acompanhamento")
    s.add_argument("--porta", type=int, default=8000)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--debug", action="store_true")
    s.set_defaults(f=cmd_dashboard)

    s = sub.add_parser("agendar", help="corre o radar diariamente (processo contínuo)")
    s.add_argument("--hora", help="HH:MM (por omissão a do config)")
    s.set_defaults(f=cmd_agendar)

    sub.add_parser("demo", help="cria dados fictícios para testar o dashboard").set_defaults(f=cmd_demo)

    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = config.carregar(args.config)
    try:
        args.f(args, cfg)
    except (ValueError, KeyError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
