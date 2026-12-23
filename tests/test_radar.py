import io
from datetime import date, timedelta
from pathlib import Path

import pytest

from radar import config, db, estatisticas, match, planilha
from radar.texto import impressao_digital

EXEMPLO = Path(__file__).resolve().parent.parent / "exemplos" / "vagas_exemplo.json"


@pytest.fixture
def cfg(tmp_path):
    exemplo = Path(__file__).resolve().parent.parent / "config.exemplo.yaml"
    c = tmp_path / "config.yaml"
    c.write_text(exemplo.read_text(encoding="utf-8"), encoding="utf-8")
    cfg = config.carregar(c)
    cfg["pesquisa"]["fontes"] = {}
    cfg["pesquisa"]["ficheiros_json"] = [str(EXEMPLO)]
    return cfg


def test_impressao_ignora_acentos_e_sufixos():
    assert impressao_digital("Nébula Pay Lda", "Senior Product Designer (Remoto)") == \
        impressao_digital("Nebula Pay", "senior product designer")


def test_modelo_detetado():
    assert match.detetar_modelo({"titulo": "Designer", "descricao": "Modelo híbrido"}) == "hibrido"
    assert match.detetar_modelo({"titulo": "Designer (Remote)"}) == "remoto"
    assert match.detetar_modelo({"titulo": "Designer", "descricao": "on-site"}) == "presencial"


def test_match_ordena_bem(cfg):
    p = cfg["perfil"]
    boa = {"titulo": "Senior Product Designer", "local": "Lisboa", "modelo": "remoto",
           "descricao": "figma design system ux research b2b saas"}
    fraca = {"titulo": "Staff Product Designer", "local": "Berlin", "descricao": "on-site"}
    assert match.calcular(boa, p)[0] >= 90
    assert match.calcular(fraca, p)[0] < match.calcular(boa, p)[0]
    assert match.calcular({"titulo": "Junior UX Designer"}, p)[0] == 0


def test_executar_dedup_e_relatorio(cfg):
    from radar.radar import executar
    r = executar(cfg, enviar_email=False)
    assert r["excluidas"] == 1                       # Junior
    titulos = [v["empresa"] for v in r["novas"]]
    assert "Nébula Pay" in titulos and titulos.count("Nébula Pay") == 1  # duplicada noutra fonte
    assert Path(r["relatorio"]).exists()
    con = db.ligar(cfg["dados"]["base_dados"])
    assert con.execute("SELECT COUNT(*) FROM referencias").fetchone()[0] == 4


def test_republicada_e_ja_candidatado(cfg):
    from radar.radar import executar
    executar(cfg, enviar_email=False)
    con = db.ligar(cfg["dados"]["base_dados"])
    vid = con.execute("SELECT id FROM vagas WHERE empresa='Pomar Bank'").fetchone()[0]
    db.mudar_etapa(con, vid, "aguardando_retorno")
    antiga = (date.today() - timedelta(days=10)).isoformat()
    con.execute("UPDATE vagas SET ultima_vez=?", (antiga,))
    con.commit()
    r = executar(cfg, enviar_email=False)
    assert [v["id"] for v in r["ja_candidatado"]] == [vid]
    assert any(v["empresa"] == "Nébula Pay" for v in r["republicadas"])


def test_etapas_e_kpis(cfg):
    con = db.ligar(cfg["dados"]["base_dados"])
    ids = [db.adicionar_manual(con, f"Product Designer {i}", f"Empresa {i}", "")[0] for i in range(4)]
    hoje = date.today().isoformat()
    for i in ids:
        db.mudar_etapa(con, i, "aguardando_retorno", data=hoje)
    db.mudar_etapa(con, ids[0], "em_triagem")
    db.mudar_etapa(con, ids[1], "em_triagem")
    db.mudar_etapa(con, ids[1], "entrevista")
    db.mudar_etapa(con, ids[2], "encerrada", com_retorno=False)
    db.mudar_etapa(con, ids[3], "encerrada")
    k = estatisticas.resumo(con, hoje[:7])["kpis"]
    assert k == {"candidaturas": 4, "com_retorno": 3, "pct_retorno": 75,
                 "avancaram": 1, "andamento": 2}
    assert db.adicionar_manual(con, "Product Designer 0", "Empresa 0", "")[1] is True
    assert db.procurar(con, "empresa 1 designer")[0]["id"] == ids[1]


def test_planilha_ida_e_volta(cfg):
    con = db.ligar(cfg["dados"]["base_dados"])
    vid, _ = db.adicionar_manual(con, "UX Designer", "Cais Software", "https://x.invalid")
    db.mudar_etapa(con, vid, "aguardando_retorno", data="2026-11-03")
    texto = planilha.exportar_texto(con).replace("aguardando_retorno", "entrevista")
    n, erros = planilha.importar(con, io.StringIO(texto))
    assert (n, erros) == (1, [])
    v = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
    assert v["etapa"] == "entrevista" and v["retorno"] == 1 and v["candidatada_em"] == "2026-11-03"


def test_dashboard_responde(cfg):
    from radar.demo import popular
    from radar.web.app import criar_app
    popular(db.ligar(cfg["dados"]["base_dados"]), cfg)
    cli = criar_app(cfg).test_client()
    for url in ["/", "/?mes=todos", "/vagas", "/vagas?etapa=todas&q=design", "/vaga/1",
                "/verificar?q=Nébula", "/planilha.csv"]:
        assert cli.get(url).status_code == 200, url
    r = cli.post("/vaga/1/etapa", data={"etapa": "a_candidatar"})
    assert r.status_code == 302


class _AvaliadorFalso:
    desligado = False

    def __init__(self):
        self.chamadas = []

    def avaliar(self, vaga):
        self.chamadas.append(vaga["titulo"])
        return {"match": 88, "resumo": "Bom encaixe.", "pontos_fortes": ["Figma"],
                "lacunas": ["Alemão"]}


def test_ia_avalia_so_vagas_novas_acima_do_minimo(cfg, monkeypatch):
    from radar import ia
    from radar.radar import executar
    falso = _AvaliadorFalso()
    monkeypatch.setattr(ia, "criar", lambda _cfg: falso)
    cfg["ia"]["minimo_regras"] = 60
    r = executar(cfg, enviar_email=False)
    assert r["avaliadas_ia"] == len(falso.chamadas) >= 1
    con = db.ligar(cfg["dados"]["base_dados"])
    v = con.execute("SELECT * FROM vagas WHERE empresa='Nébula Pay'").fetchone()
    assert v["match"] == 88 and v["ia_resumo"] == "Bom encaixe." and v["match_regras"] is not None
    # segunda execução: vagas já vistas não voltam a ser avaliadas e a nota da IA mantém-se
    falso.chamadas.clear()
    executar(cfg, enviar_email=False)
    assert falso.chamadas == []
    assert con.execute("SELECT match FROM vagas WHERE id=?", (v["id"],)).fetchone()[0] == 88
    from radar.web.app import criar_app
    pagina = criar_app(cfg).test_client().get(f"/vaga/{v['id']}").get_data(as_text=True)
    assert "Avaliação do Claude" in pagina and "Alemão" in pagina


def test_ia_desligada_sem_cv(cfg):
    from radar import ia
    cfg["ia"]["ativo"] = True
    cfg["ia"]["cv"] = "nao-existe.md"
    assert ia.criar(cfg) is None


def test_relatorio_markdown_para_issue(cfg):
    from radar.radar import executar
    r = executar(cfg, enviar_email=False)
    md = (Path(cfg["relatorio"]["pasta"]) / "ultimo.md").read_text(encoding="utf-8")
    assert "### Novas oportunidades" in md and "Nébula Pay" in md
    assert md.count("\n| ") >= len(r["novas"]) + 1


def test_config_actions_valido():
    raiz = Path(__file__).resolve().parent.parent
    cfg = config.carregar(raiz / "config.actions.yaml")
    assert cfg["relatorio"]["email"]["ativo"] is False and cfg["ia"]["ativo"] is False


def test_remoto_restrito_a_outro_pais_penaliza(cfg):
    p = cfg["perfil"]
    base = {"titulo": "Senior Product Designer", "modelo": "remoto", "descricao": "figma"}
    fora = match.calcular({**base, "local": "United States"}, p)[0]
    dentro = match.calcular({**base, "local": "Portugal"}, p)[0]
    assert dentro - fora >= 40


def test_local_eures_regioes():
    from radar.fontes import _local_eures
    assert _local_eures({"PT": ["PT192", "PT16E"]}) == "Centro, Portugal"
    assert _local_eures({"PT": [None]}) == "Portugal"
    assert _local_eures({"PT": ["PT1A0"], "ES": ["ES30"]}) == "Grande Lisboa, Portugal; Spain"


def test_fontes_portugal_com_respostas_simuladas(monkeypatch):
    from radar import fontes

    class Resp:
        def __init__(self, dados): self.dados = dados
        def json(self): return self.dados
        def raise_for_status(self): pass

    landing = [{"id": 1, "title": "Senior Database Analyst", "remote": False,
                "url": "https://landing.jobs/at/we-are-meta/senior-database-analyst",
                "locations": [{"city": "Lisbon", "country_code": "PT"}], "tags": ["SQL"],
                "role_description": "<p>Oracle</p>", "published_at": "2025-01-01T00:00:00Z"}]
    paginas = iter([landing, []])
    monkeypatch.setattr(fontes, "_get", lambda *a, **k: Resp(next(paginas)))
    v = list(fontes.landingjobs(["database"]))[0]
    assert (v["empresa"], v["local"], v["publicada_em"]) == ("We Are Meta", "Lisbon, Portugal", None)

    eures = {"numberRecords": 1, "jvs": [{"id": "X1", "title": "Senior QA Engineer",
             "employer": {"name": "retarus GmbH"}, "locationMap": {"PT": [None]},
             "description": "Testes &amp; automação", "creationDate": "1767414600253"}]}
    monkeypatch.setattr(fontes.requests, "post", lambda *a, **k: Resp(eures))
    v = list(fontes.eures(["qa"]))[0]
    assert v["empresa"] == "retarus GmbH" and v["local"] == "Portugal"
    assert v["url"].endswith("/jv-details/X1?lang=pt") and v["descricao"] == "Testes & automação"


def test_botao_candidatar_regista_candidatura(cfg):
    from radar.web.app import criar_app
    con = db.ligar(cfg["dados"]["base_dados"])
    vid, _ = db.adicionar_manual(con, "QA Engineer", "Cais Software", "https://x.invalid/1")
    con.commit()
    cli = criar_app(cfg).test_client()
    assert "Candidatar-me" in cli.get("/vagas?etapa=nova&min=0").get_data(as_text=True)
    r = cli.post(f"/api/vaga/{vid}/candidatar").get_json()
    assert r == {"novo": True, "etapa": "aguardando_retorno", "rotulo": "Aguardando retorno"}
    v = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
    assert v["candidatada_em"] == date.today().isoformat()
    assert cli.post(f"/api/vaga/{vid}/candidatar").get_json()["novo"] is False
    assert cli.post("/api/vaga/9999/candidatar").status_code == 404


def test_carta_de_apresentacao(cfg, monkeypatch):
    from radar import ia
    from radar.web.app import criar_app
    con = db.ligar(cfg["dados"]["base_dados"])
    vid, _ = db.adicionar_manual(con, "Database Analyst", "Farol Cloud", "https://x.invalid/2")
    con.commit()
    cli = criar_app(cfg).test_client()
    # IA desligada: mostra o motivo em vez de falhar
    pagina = cli.post(f"/vaga/{vid}/carta", follow_redirects=True).get_data(as_text=True)
    assert "a IA está desligada" in pagina

    class Falso:
        def gerar_carta(self, vaga):
            return f"Caro/a responsável,\nCandidato-me a {vaga['titulo']}."
    monkeypatch.setattr(ia, "para_cartas", lambda _cfg: Falso())
    pagina = cli.post(f"/vaga/{vid}/carta", follow_redirects=True).get_data(as_text=True)
    assert "Candidato-me a Database Analyst" in pagina and "texto-carta" in pagina


# --------------------------------------------------------------------------- #
# Alertas do LinkedIn por e-mail (exemplo fictício, no formato real dos alertas)
_LI = "https://www.linkedin.com/comm/jobs/view/{id}/?trackingId=x&trk=eml-{trk}_{id}"
ALERTA_TEXTO = f"""________________________________
De: Alertas de vaga do LinkedIn <jobalerts-noreply@linkedin.com>
Assunto: Empresa Alfa está contratando para o cargo de Desenvolvedor Plsql

Olá. Empresa Alfa está contratando para uma vaga de Desenvolvedor Plsql. Isso é baseado no seu alerta de “Desenvolvedor de SQL”.
[LinkedIn] <https://www.linkedin.com/comm/feed/?trk=x>
[Empresa Alfa] <{_LI.format(id=111, trk='company_logo')}> <{_LI.format(id=111, trk='job_posting')}>
Desenvolvedor Plsql <{_LI.format(id=111, trk='jobcard_body')}>

Empresa Alfa · Lisboa, Portugal (Híbrido)

[Pessoa Fictícia]

2 conexões

[Candidatura simplificada]

[Beta IT] <{_LI.format(id=222, trk='company_logo')}> <{_LI.format(id=222, trk='job_posting')}>
DBA de SQL <{_LI.format(id=222, trk='jobcard_body')}>

Beta IT · Lisboa e Região (Híbrido)

€ 1,8 mil-€ 3,5 mil por mês

[Gama] <{_LI.format(id=333, trk='company_logo')}> <{_LI.format(id=333, trk='job_posting')}>
Data Engineer <{_LI.format(id=333, trk='jobcard_body')}>

Gama · Portugal (Remoto)

<https://www.linkedin.com/comm/jobs/search-results/?keywords=SQL>
Ver vagas novas <https://www.linkedin.com/comm/jobs/search-results/?keywords=SQL>
"""

ALERTA_HTML = f"""<html><body><table>
<tr><td><p>Isso é baseado no seu alerta de “Consultor”.</p></td></tr>
<tr><td><a href="{_LI.format(id=444, trk='company_logo')}"><img alt="Delta" src="x.png"></a></td>
<td><a href="{_LI.format(id=444, trk='jobcard_body')}"><span>Data Consultant</span></a>
<p>Delta · Porto (Presencial)</p></td></tr>
</table></body></html>"""


def _eml(corpo, tipo="plain"):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = "alertas@example.com"
    m["Subject"] = "FW: alerta"
    m["Date"] = "Fri, 04 Dec 2026 09:15:13 +0000"
    m.set_content(corpo, subtype=tipo)
    return m.as_bytes()


def test_linkedin_texto():
    from radar.linkedin_email import vagas_da_mensagem
    vagas = {v["id_externo"]: v for v in vagas_da_mensagem(_eml(ALERTA_TEXTO), "Portugal")}
    assert set(vagas) == {"111", "222", "333"}
    a = vagas["111"]
    assert (a["titulo"], a["empresa"], a["local"], a["modelo"]) == \
        ("Desenvolvedor Plsql", "Empresa Alfa", "Lisboa, Portugal", "hibrido")
    assert a["url"] == "https://www.linkedin.com/jobs/view/111/"
    assert a["publicada_em"] == "2026-12-04"
    assert a["tags"] == ["Desenvolvedor de SQL"]
    assert vagas["222"]["local"] == "Lisboa e Região, Portugal"
    assert "por mês" in vagas["222"]["descricao"]
    assert vagas["333"]["modelo"] == "remoto" and vagas["333"]["local"] == "Portugal"


def test_linkedin_html():
    from radar.linkedin_email import vagas_da_mensagem
    [v] = vagas_da_mensagem(_eml(ALERTA_HTML, "html"))
    assert (v["id_externo"], v["titulo"], v["empresa"], v["local"], v["modelo"]) == \
        ("444", "Data Consultant", "Delta", "Porto", "presencial")


def test_linkedin_pasta_eml_entra_no_radar(cfg, tmp_path):
    from radar.radar import executar
    (tmp_path / "a.eml").write_bytes(_eml(ALERTA_TEXTO))
    (tmp_path / "b.eml").write_bytes(_eml(ALERTA_TEXTO))  # repetido: não duplica
    cfg["pesquisa"]["ficheiros_json"] = []
    cfg["pesquisa"]["dias_maximos"] = 100000
    cfg["pesquisa"]["linkedin_email"] = {"ativo": True, "pasta_eml": str(tmp_path),
                                         "pais": "Portugal"}
    executar(cfg, enviar_email=False)
    con = db.ligar(cfg["dados"]["base_dados"])
    linhas = con.execute("SELECT titulo, url FROM vagas").fetchall()
    assert len(linhas) == 3
    assert all("linkedin.com/jobs/view/" in r["url"] for r in linhas)
def test_relatorio_candidaturas(cfg):
    from radar.web.app import criar_app
    con = db.ligar(cfg["dados"]["base_dados"])
    hoje = date.today()
    ids = [db.adicionar_manual(con, f"QA Engineer {i}", f"Empresa {i}", "")[0] for i in range(4)]
    db.mudar_etapa(con, ids[0], "aguardando_retorno", data=(hoje - timedelta(days=20)).isoformat())
    db.mudar_etapa(con, ids[1], "aguardando_retorno", data=(hoje - timedelta(days=3)).isoformat())
    db.mudar_etapa(con, ids[2], "aguardando_retorno", data=(hoje - timedelta(days=10)).isoformat())
    db.mudar_etapa(con, ids[2], "em_triagem", data=(hoje - timedelta(days=6)).isoformat())
    db.mudar_etapa(con, ids[3], "aguardando_retorno", data=(hoje - timedelta(days=30)).isoformat())
    db.mudar_etapa(con, ids[3], "encerrada", com_retorno=False)
    con.commit()

    r = estatisticas.candidaturas(con)
    assert r["resumo"] == {"enviadas": 4, "com_resposta": 1, "pct_resposta": 25, "a_aguardar": 2,
                           "follow_up": 1, "sem_resposta_encerradas": 1, "dias_medio_resposta": 4}
    assert [l["id"] for l in estatisticas.candidaturas(con, "follow_up")["linhas"]] == [ids[0]]
    assert [l["id"] for l in estatisticas.candidaturas(con, "com_resposta")["linhas"]] == [ids[2]]

    cli = criar_app(cfg).test_client()
    pagina = cli.get("/candidaturas").get_data(as_text=True)
    assert "Fazer follow-up" in pagina and "QA Engineer 0" in pagina
    cli.post(f"/vaga/{ids[0]}/resposta", data={"tipo": "recusa"})
    v = con.execute("SELECT etapa, retorno FROM vagas WHERE id=?", (ids[0],)).fetchone()
    assert (v["etapa"], v["retorno"]) == ("encerrada", 1)
    assert cli.post(f"/vaga/{ids[1]}/resposta", data={"tipo": "x"}).status_code == 400


def test_voltar_a_nova_anula_candidatura(cfg):
    con = db.ligar(cfg["dados"]["base_dados"])
    vid, _ = db.adicionar_manual(con, "QA Engineer", "Empresa Teste", "")
    assert db.candidatar(con, vid)
    db.mudar_etapa(con, vid, "nova")
    v = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
    assert (v["etapa"], v["candidatada_em"], v["retorno"]) == ("nova", None, 0)
    assert db.candidatar(con, vid)  # pode voltar a candidatar-se mais tarde


# --------------------------------------------------------------------------- #
# Candidaturas e recusas a partir dos e-mails do LinkedIn
_URL_LI = "https://www.linkedin.com/comm/jobs/view/{}/?trackingId=x&lipi=urn%3Ali%3Apage%3A{}"

CAND_ENVIADA = f"""________________________________
De: LinkedIn <jobs-noreply@linkedin.com>
Assunto: Ana, sua candidatura foi enviada à Empresa Beta
Sua candidatura foi enviada à Empresa Beta
[LinkedIn] <https://www.linkedin.com/comm/feed/>
Sua candidatura foi enviada à Empresa Beta
[Empresa Beta] <{_URL_LI.format(555, "email_application_confirmation_01")}>  <{_URL_LI.format(555, "x")}>
Data Engineer <{_URL_LI.format(555, "email_application_confirmation_01")}>
Empresa Beta · Portugal (Remoto)
Candidatou-se em 22 de dezembro de 2026
Veja vagas semelhantes que podem ser do seu interesse
[Outra] <{_URL_LI.format(666, "x")}>
Data Analyst <{_URL_LI.format(666, "x")}>
Outra · Lisboa (Remoto)
"""

CAND_RECUSA = f"""________________________________
De: LinkedIn <jobs-noreply@linkedin.com>
Assunto: Sua candidatura a Data Engineer na Empresa Beta
Sua atualização da Empresa Beta
[Empresa Beta] <{_URL_LI.format(555, "email_jobs_application_rejected_01")}>
Data Engineer <{_URL_LI.format(555, "email_jobs_application_rejected_01")}>
Empresa Beta · Portugal
Candidatou-se em 22 de dez.
Agradecemos seu interesse na vaga de Data Engineer da Empresa Beta em: Portugal. Infelizmente, não daremos prosseguimento à sua candidatura.
As melhores vagas para suas competências
Senior BI Analyst <{_URL_LI.format(777, "x")}>
ARRISE · Portugal
"""


def _eml_data(corpo, data):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"] = "eu@example.com"
    m["Subject"] = "FW: candidatura"
    m["Date"] = data
    m.set_content(corpo)
    return m.as_bytes()


def test_linkedin_candidatura_enviada_e_recusa():
    from radar.linkedin_candidaturas import candidatura_da_mensagem
    e = candidatura_da_mensagem(_eml_data(CAND_ENVIADA, "Tue, 22 Dec 2026 09:24:07 +0000"))
    assert (e["tipo"], e["id_externo"], e["titulo"], e["empresa"], e["local"], e["modelo"]) == \
        ("enviada", "555", "Data Engineer", "Empresa Beta", "Portugal", "remoto")
    assert e["candidatada_em"] == "2026-12-22"
    r = candidatura_da_mensagem(_eml_data(CAND_RECUSA, "Sat, 02 Jan 2027 17:34:34 +0000"))
    assert (r["tipo"], r["id_externo"], r["recebido_em"]) == ("recusada", "555", "2027-01-02")
    assert r["candidatada_em"] == "2026-12-22"  # "22 de dez." sem ano: o ano anterior
    assert candidatura_da_mensagem(_eml(ALERTA_TEXTO)) is None  # alerta de vagas


def test_linkedin_candidaturas_atualizam_etapas(cfg, tmp_path):
    from radar import linkedin_candidaturas as LC
    (tmp_path / "1.eml").write_bytes(_eml_data(CAND_ENVIADA, "Tue, 22 Dec 2026 09:24:07 +0000"))
    cfg["pesquisa"]["linkedin_email"] = {"ativo": True, "pasta_eml": str(tmp_path)}
    con = db.ligar(cfg["dados"]["base_dados"])
    r = LC.sincronizar(cfg, con)
    [v] = con.execute("SELECT * FROM vagas").fetchall()  # criada a partir do e-mail
    assert len(r["enviadas"]) == 1 and v["fonte"] == "linkedin"
    assert (v["etapa"], v["candidatada_em"]) == ("aguardando_retorno", "2026-12-22")
    assert LC.sincronizar(cfg, con) == {"enviadas": [], "encerradas": []}  # sem duplicar
    (tmp_path / "2.eml").write_bytes(_eml_data(CAND_RECUSA, "Wed, 23 Dec 2026 17:34:34 +0000"))
    r = LC.sincronizar(cfg, con)
    v = con.execute("SELECT * FROM vagas").fetchone()
    assert r["encerradas"] == [v["id"]]
    assert (v["etapa"], v["retorno"], v["candidatada_em"]) == ("encerrada", 1, "2026-12-22")
    assert con.execute("SELECT data FROM historico WHERE etapa='encerrada'").fetchone()[0] == \
        "2026-12-23"


def test_linkedin_recusa_de_vaga_ja_no_radar(cfg):
    from radar import linkedin_candidaturas as LC
    con = db.ligar(cfg["dados"]["base_dados"])
    v = {"fonte": "linkedin", "id_externo": "555", "titulo": "Data Engineer",
         "empresa": "Empresa Beta", "url": "https://www.linkedin.com/jobs/view/555/"}
    vid, _ = db.registar_vaga(con, v, 50, [], "remoto")
    cand = LC.candidatura_da_mensagem(_eml_data(CAND_RECUSA, "Wed, 23 Dec 2026 17:34:34 +0000"))
    r = LC.aplicar(con, [cand], cfg)
    linha = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
    assert r == {"enviadas": [vid], "encerradas": [vid]}
    assert (linha["etapa"], linha["candidatada_em"]) == ("encerrada", "2026-12-22")
    assert con.execute("SELECT COUNT(*) FROM vagas").fetchone()[0] == 1
