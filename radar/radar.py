"""Execução diária do radar: recolher → pontuar → registar → relatório."""
from __future__ import annotations

import json
import logging
import smtplib
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path

from . import db, fontes, ia, match
from .match import ROTULO_MODELO

log = logging.getLogger("radar")


def executar(cfg: dict, enviar_email: bool = True) -> dict:
    perfil, pesquisa = cfg["perfil"], cfg["pesquisa"]
    con = db.ligar(cfg["dados"]["base_dados"])
    inicio = db.agora()
    exec_id = con.execute("INSERT INTO execucoes (inicio) VALUES (?)", (inicio,)).lastrowid
    con.commit()

    vagas, erros = fontes.recolher(cfg)
    avaliador = ia.criar(cfg)
    cfg_ia = cfg.get("ia") or {}
    chamadas_ia = 0
    limite = (date.today() - timedelta(days=pesquisa["dias_maximos"])).isoformat()

    resultado = {"novas": [], "republicadas": [], "ja_candidatado": [],
                 "excluidas": 0, "antigas": 0, "recolhidas": len(vagas), "erros": erros,
                 "avaliadas_ia": 0}
    vistos: set[tuple[str, str]] = set()
    for v in vagas:
        chave = (v["fonte"], v["id_externo"])
        if chave in vistos:
            continue
        vistos.add(chave)
        if v.get("publicada_em") and v["publicada_em"] < limite:
            resultado["antigas"] += 1
            continue
        if match.excluida(v, perfil):
            resultado["excluidas"] += 1
            continue
        pontos, motivos = match.calcular(v, perfil)
        modelo = match.detetar_modelo(v)
        vid, estado = db.registar_vaga(con, v, pontos, motivos, modelo,
                                       pesquisa["dias_republicacao"])
        if (avaliador and not avaliador.desligado and estado == "nova"
                and pontos >= cfg_ia.get("minimo_regras", 40)
                and chamadas_ia < cfg_ia.get("maximo_por_execucao", 40)):
            chamadas_ia += 1
            avaliacao = avaliador.avaliar({**v, "modelo": modelo})
            if avaliacao:
                db.guardar_ia(con, vid, avaliacao)
                resultado["avaliadas_ia"] += 1
        linha = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
        if estado in ("nova", "republicada") and linha["candidatada_em"]:
            resultado["ja_candidatado"].append(dict(linha))
        elif estado == "nova" and linha["match"] >= perfil["match_minimo"]:
            resultado["novas"].append(dict(linha))
        elif estado == "republicada" and linha["match"] >= perfil["match_minimo"]:
            resultado["republicadas"].append(dict(linha))
    con.commit()

    # Candidaturas enviadas e recusas que chegaram por e-mail do LinkedIn
    li = pesquisa.get("linkedin_email") or {}
    resultado["candidaturas_linkedin"] = {"enviadas": [], "encerradas": []}
    if li.get("ativo") and li.get("candidaturas", True):
        from . import linkedin_candidaturas
        try:
            resultado["candidaturas_linkedin"] = linkedin_candidaturas.sincronizar(cfg, con)
        except Exception as exc:  # noqa: BLE001 - o radar continua sem isto
            con.rollback()
            erros["linkedin_candidaturas"] = str(exc)
            log.warning("Candidaturas do LinkedIn: %s", exc)

    for k in ("novas", "republicadas"):
        resultado[k].sort(key=lambda l: -l["match"])

    caminho = escrever_relatorio(cfg, resultado)
    con.execute("""UPDATE execucoes SET fim=?, recolhidas=?, novas=?, republicadas=?, erros=?,
                   relatorio=? WHERE id=?""",
                (db.agora(), len(vagas), len(resultado["novas"]), len(resultado["republicadas"]),
                 json.dumps(erros, ensure_ascii=False), str(caminho), exec_id))
    con.commit()
    con.close()
    resultado["relatorio"] = str(caminho)

    if enviar_email and cfg["relatorio"]["email"].get("ativo"):
        try:
            enviar(cfg, caminho, resultado)
        except Exception as exc:  # noqa: BLE001
            log.warning("Falha ao enviar e-mail: %s", exc)
    return resultado


# --------------------------------------------------------------------------- #
def _linhas_html(vagas: list[dict], maximo: int) -> str:
    if not vagas:
        return '<p class="vazio">Nada por aqui hoje.</p>'
    out = ['<div class="caixa"><table><tr><th>Match</th><th>Vaga</th><th>Empresa</th><th>Modelo</th>'
           '<th>Local</th><th>Fonte</th><th>Porquê</th></tr>']
    for v in vagas[:maximo]:
        motivos = v.get("ia_resumo") or ", ".join(json.loads(v["motivos"]))
        out.append(
            f'<tr><td class="m"><span class="{"alto" if v["match"] >= 70 else ""}">{v["match"]}%</span></td>'
            f'<td><a href="{escape(v["url"])}">{escape(v["titulo"])}</a>'
            f'<div class="id">#{v["id"]}</div></td>'
            f'<td>{escape(v["empresa"])}</td><td>{ROTULO_MODELO.get(v["modelo"], "—")}</td>'
            f'<td>{escape(v["local"] or "—")}</td><td>{escape(v["fonte"])}</td>'
            f'<td class="mot">{escape(motivos)}</td></tr>')
    out.append("</table></div>")
    if len(vagas) > maximo:
        out.append(f'<p class="vazio">+ {len(vagas) - maximo} vagas no dashboard.</p>')
    return "\n".join(out)


def gerar_html(cfg: dict, r: dict) -> str:
    maximo = cfg["relatorio"]["maximo_vagas"]
    hoje = datetime.now().strftime("%d/%m/%Y %H:%M")
    ja = "".join(f'<li><b>{escape(v["titulo"])}</b> — {escape(v["empresa"])} '
                 f'(candidatura em {v["candidatada_em"]}, etapa: {escape(v["etapa"])})</li>'
                 for v in r["ja_candidatado"]) or "<li>Nenhuma.</li>"
    erros = "".join(f"<li>{escape(k)}: {escape(v)}</li>" for k, v in r["erros"].items())
    return f"""<!DOCTYPE html><html lang="pt"><head><meta charset="utf-8">
<title>Radar de Vagas — {hoje}</title><style>
body{{font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,Arial,sans-serif;max-width:1100px;
margin:0 auto;padding:32px 16px 48px;color:#16161a;background:#f4f4f6;-webkit-font-smoothing:antialiased}}
h1{{font-size:38px;font-weight:800;letter-spacing:-1.4px;margin:0}}
h1 span{{background:linear-gradient(90deg,#ff6b00,#ff8a3d);-webkit-background-clip:text;background-clip:text;color:transparent}}
h1+p{{color:#6b6b76;margin:6px 0 0}}
h2{{font-size:22px;font-weight:750;letter-spacing:-.4px;margin:36px 0 12px}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:24px 0}}
.kpis div{{background:#fff;border:1px solid rgba(17,17,26,.08);border-radius:18px;padding:16px 18px;
color:#6b6b76;font-size:13px;font-weight:600;box-shadow:0 1px 2px rgba(17,17,26,.04),0 8px 24px rgba(17,17,26,.06)}}
.kpis b{{display:block;font-size:34px;font-weight:800;letter-spacing:-1px;color:#16161a;margin-top:6px}}
.kpis div:first-child{{background:linear-gradient(135deg,#ff6b00,#ff8a3d);color:rgba(255,255,255,.9);border-color:transparent;
box-shadow:0 10px 30px rgba(255,107,0,.3)}} .kpis div:first-child b{{color:#fff}}
.caixa,ul{{background:#fff;border:1px solid rgba(17,17,26,.08);border-radius:18px;overflow:hidden;
box-shadow:0 1px 2px rgba(17,17,26,.04),0 8px 24px rgba(17,17,26,.06)}}
.caixa{{overflow-x:auto}} ul{{padding:14px 18px 14px 36px;margin:0}} li{{margin:4px 0}}
table{{border-collapse:collapse;width:100%;font-size:14px}}
th,td{{text-align:left;padding:12px 14px;border-bottom:1px solid rgba(17,17,26,.08);vertical-align:top}}
tr:last-child td{{border-bottom:0}}
th{{font-size:11px;font-weight:650;text-transform:uppercase;letter-spacing:.6px;color:#6b6b76}}
.m span{{display:inline-block;min-width:48px;text-align:center;padding:4px 10px;border-radius:999px;
font-weight:700;font-size:12px;background:#f0f0f3;color:#6b6b76}}
.m span.alto{{background:linear-gradient(135deg,#ff6b00,#ff8a3d);color:#fff}}
.mot,.id{{color:#6b6b76;font-size:12px}} .vazio{{color:#6b6b76}}
a{{color:#16161a;font-weight:650;text-decoration:none}} a:hover{{color:#c24f00}}
@media (max-width:700px){{.kpis{{grid-template-columns:repeat(2,1fr)}}}}
</style></head><body>
<h1>Radar de <span>Vagas</span></h1><p>Relatório de {hoje}</p>
<div class="kpis"><div>Novas com match<b>{len(r['novas'])}</b></div>
<div>Republicadas<b>{len(r['republicadas'])}</b></div>
<div>Já candidatado<b>{len(r['ja_candidatado'])}</b></div>
<div>Analisadas<b>{r['recolhidas']}</b></div></div>
<h2>Novas oportunidades</h2>{_linhas_html(r['novas'], maximo)}
<h2>Republicadas</h2>{_linhas_html(r['republicadas'], maximo)}
<h2>Vagas a que já te candidataste e reapareceram</h2><ul>{ja}</ul>
{"<h2>Fontes com erro</h2><ul>" + erros + "</ul>" if erros else ""}
<p class="vazio">{r['excluidas']} excluídas pelas regras · {r['antigas']} demasiado antigas{
f" · {r['avaliadas_ia']} avaliadas pelo Claude" if r.get('avaliadas_ia') else ""}.</p>
</body></html>"""


def _md(texto: str) -> str:
    """Escapa texto para uma célula de tabela Markdown."""
    return (texto or "—").replace("|", "\\|").replace("\n", " ").strip()


def _curto(texto: str | None, maximo: int = 60) -> str:
    texto = texto or ""
    return texto if len(texto) <= maximo else texto[:maximo].rsplit(",", 1)[0] + "…"


def gerar_markdown(cfg: dict, r: dict, limite_chars: int = 60000) -> str:
    """Relatório em Markdown (usado nas issues do GitHub)."""
    maximo = cfg["relatorio"]["maximo_vagas"]
    linhas = [f"**{len(r['novas'])}** novas com match · **{len(r['republicadas'])}** republicadas · "
              f"**{r['recolhidas']}** analisadas", ""]

    def tabela(titulo, vagas):
        linhas.extend([f"### {titulo}", ""])
        if not vagas:
            linhas.extend(["_Nada por aqui hoje._", ""])
            return
        linhas.extend(["| Match | Vaga | Empresa | Modelo | Local | Porquê |",
                       "|---:|---|---|---|---|---|"])
        for v in vagas[:maximo]:
            porque = v.get("ia_resumo") or ", ".join(json.loads(v["motivos"]))
            url = v["url"].replace(")", "%29").replace(" ", "%20")
            linhas.append(f"| {v['match']}% | [{_md(v['titulo'])}]({url}) | {_md(v['empresa'])} | "
                          f"{ROTULO_MODELO.get(v['modelo'], '—')} | {_md(_curto(v['local']))} | {_md(porque)} |")
        if len(vagas) > maximo:
            linhas.append(f"\n_+ {len(vagas) - maximo} vagas no dashboard._")
        linhas.append("")

    tabela("Novas oportunidades", r["novas"])
    tabela("Republicadas", r["republicadas"])
    if r["erros"]:
        # fontes públicas mostram o motivo; RSS/JSON podem ter URLs privados
        linhas.append("Fontes com erro: " + "; ".join(
            f"{n} ({_md(e[:80])})" if ":" not in n else n.split(":")[0]
            for n, e in r["erros"].items()))
    texto = "\n".join(linhas)
    if len(texto) > limite_chars:  # limite de tamanho das issues do GitHub
        texto = texto[:limite_chars].rsplit("\n", 1)[0] + "\n\n_(relatório cortado)_"
    return texto


def escrever_relatorio(cfg: dict, r: dict) -> Path:
    pasta = Path(cfg["relatorio"]["pasta"])
    pasta.mkdir(parents=True, exist_ok=True)
    caminho = pasta / f"radar-{datetime.now():%Y-%m-%d_%H%M}.html"
    caminho.write_text(gerar_html(cfg, r), encoding="utf-8")
    (pasta / "ultimo.md").write_text(gerar_markdown(cfg, r), encoding="utf-8")
    return caminho


def enviar(cfg: dict, caminho: Path, r: dict) -> None:
    import os
    e = cfg["relatorio"]["email"]
    msg = EmailMessage()
    msg["Subject"] = (f"Radar de Vagas: {len(r['novas'])} novas, "
                      f"{len(r['republicadas'])} republicadas")
    msg["From"] = e["de"]
    msg["To"] = e["para"]
    msg.set_content("Abre a versão HTML deste e-mail para ver o relatório.")
    msg.add_alternative(caminho.read_text(encoding="utf-8"), subtype="html")
    with smtplib.SMTP(e["smtp_host"], int(e.get("smtp_porta", 587))) as s:
        s.starttls()
        s.login(e["utilizador"], os.environ[e.get("senha_env", "RADAR_SMTP_SENHA")])
        s.send_message(msg)
