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
