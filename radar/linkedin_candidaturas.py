"""Candidaturas do LinkedIn a partir dos e-mails de confirmação e de resposta.

Quando te candidatas no LinkedIn chega um e-mail "Nuno, sua candidatura foi enviada
à <empresa>" com a vaga e a data ("Candidatou-se em 22 de dezembro de 2026"). Quando
a empresa recusa chega "Sua candidatura a <cargo> na <empresa>" com "Infelizmente,
não daremos prosseguimento à sua candidatura".

Este módulo lê esses e-mails (diretos ou reencaminhados, em português ou inglês) e:

* regista a vaga como "Aguardando retorno" com a data em que te candidataste;
* encerra-a (com retorno) quando chega a recusa.

A vaga é encontrada pelo número do LinkedIn (`jobs/view/<id>`); se ainda não estiver
no radar, é criada com os dados do e-mail.
"""
from __future__ import annotations

import email
import email.policy
import imaplib
import logging
import os
import re
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

from . import db, etapas as E, match
from .linkedin_email import _LINHA_TITULO, _MESES_IMAP, _corpo, _modelo_e_local

log = logging.getLogger("radar.linkedin")

_MESES = {
    "jan": 1, "fev": 2, "feb": 2, "mar": 3, "abr": 4, "apr": 4, "mai": 5, "may": 5,
    "jun": 6, "jul": 7, "ago": 8, "aug": 8, "set": 9, "sep": 9, "out": 10, "oct": 10,
    "nov": 11, "dez": 12, "dec": 12,
}
# "Candidatou-se em 22 de dezembro de 2026" / "Candidatou-se em 22 de dez."
_CANDIDATOU_PT = re.compile(r"Candidatou-se em (\d{1,2}) de ([a-zç]+)\.?(?: de (\d{4}))?", re.I)
# "Applied on December 22, 2026" / "Applied on Dec 22"
_CANDIDATOU_EN = re.compile(r"Applied on ([A-Za-z]+)\.? (\d{1,2})(?:, (\d{4}))?", re.I)
# Os links do LinkedIn trazem o nome do modelo do e-mail (igual em todas as línguas):
# email_application_confirmation... e email_jobs_application_rejected...
_ENVIADA = re.compile(r"application_confirmation|candidatura foi enviada|application was sent",
                      re.I)
_RECUSA = re.compile(
    r"application_rejected|não daremos prosseguimento|não vamos prosseguir|"
    r"não iremos prosseguir|decidimos (?:avançar|seguir) com outr|"
    r"not (?:be )?moving forward|decided to (?:move forward|proceed|pursue) with other|"
    r"will not be proceeding", re.I)
_ASSUNTO_IMAP = ("candidatura", "application")


def _data_candidatura(texto: str, recebido: date | None) -> str | None:
    dia = mes = ano = None
    m = _CANDIDATOU_PT.search(texto)
    if m:
        dia, mes, ano = m.group(1), m.group(2), m.group(3)
    else:
        m = _CANDIDATOU_EN.search(texto)
        if m:
            mes, dia, ano = m.group(1), m.group(2), m.group(3)
    if not m:
        return None
    n_mes = _MESES.get(mes[:3].lower())
    if not n_mes:
        return None
    if ano:
        n_ano = int(ano)
    else:  # sem ano: o mais recente que não passe da data do e-mail
        ref = recebido or date.today()
        n_ano = ref.year if (n_mes, int(dia)) <= (ref.month, ref.day) else ref.year - 1
    try:
        return date(n_ano, n_mes, int(dia)).isoformat()
    except ValueError:
        return None


def candidatura_do_texto(texto: str, recebido: date | None = None) -> dict | None:
    """Lê um e-mail de candidatura do LinkedIn. Devolve None se não for um."""
    enviada, recusada = bool(_ENVIADA.search(texto)), bool(_RECUSA.search(texto))
    if not (enviada or recusada):
        return None
    linhas = [ln.strip() for ln in texto.splitlines()]
    # a vaga da candidatura é a última antes de "Candidatou-se em" (as que vêm
    # depois são sugestões de vagas semelhantes)
    fim = next((i for i, ln in enumerate(linhas)
                if _CANDIDATOU_PT.search(ln) or _CANDIDATOU_EN.search(ln)), None)
    if fim is None:
        return None
    vaga = None
    for i in range(fim - 1, -1, -1):
        m = _LINHA_TITULO.match(linhas[i])
        if m:
            vaga = {"id_externo": m.group("id"), "titulo": m.group("titulo").strip(),
                    "empresa": "", "local": "", "modelo": None}
            for seguinte in linhas[i + 1:fim]:
                if " · " in seguinte:
                    emp, _, resto = seguinte.partition(" · ")
                    vaga["empresa"] = emp.strip()
                    vaga["local"], vaga["modelo"] = _modelo_e_local(resto)
                    vaga["modelo"] = vaga["modelo"] or None
                    break
            break
    if vaga is None:
        return None
    return {**vaga,
            "tipo": "recusada" if recusada else "enviada",
            "candidatada_em": _data_candidatura(linhas[fim], recebido),
            "recebido_em": recebido.isoformat() if recebido else None,
            "url": f"https://www.linkedin.com/jobs/view/{vaga['id_externo']}/"}


def candidatura_da_mensagem(dados: bytes) -> dict | None:
    msg = email.message_from_bytes(dados, policy=email.policy.default)
    recebido = None
    try:
        recebido = parsedate_to_datetime(msg["Date"]).date()
    except (TypeError, ValueError):
        pass
    return candidatura_do_texto(_corpo(msg), recebido)


# --------------------------------------------------------------------------- #
def _de_imap(c: dict) -> list[dict]:
    utilizador = c.get("utilizador") or os.environ.get("RADAR_GMAIL_UTILIZADOR", "")
    senha = os.environ.get(c.get("senha_env") or "RADAR_GMAIL_SENHA", "")
    if not utilizador or not senha:
        raise RuntimeError(
            "falta o utilizador ou a senha do e-mail: define pesquisa.linkedin_email.utilizador "
            f"e a variável de ambiente {c.get('senha_env') or 'RADAR_GMAIL_SENHA'}")
    d = date.today() - timedelta(days=int(c.get("dias_candidaturas") or c.get("dias") or 30))
    desde = f"{d.day:02d}-{_MESES_IMAP[d.month - 1]}-{d.year}"
    pasta = c.get("pasta_candidaturas") or "INBOX"
    encontradas = []
    with imaplib.IMAP4_SSL(c.get("servidor") or "imap.gmail.com",
                           int(c.get("porta") or 993)) as imap:
        imap.login(utilizador, senha)
        estado, _ = imap.select(f'"{pasta}"', readonly=True)
        if estado != "OK":
            raise RuntimeError(f"pasta/etiqueta “{pasta}” não encontrada no e-mail")
        ids: set[bytes] = set()
        for termo in _ASSUNTO_IMAP:
            estado, r = imap.search(None, f'(SINCE {desde} SUBJECT "{termo}")')
            if estado == "OK":
                ids.update((r[0] or b"").split())
        for num in sorted(ids, key=int):
            estado, partes = imap.fetch(num, "(BODY.PEEK[])")
            if estado == "OK" and partes and isinstance(partes[0], tuple):
                cand = candidatura_da_mensagem(partes[0][1])
                if cand:
                    encontradas.append(cand)
    return encontradas


def ler(c: dict) -> list[dict]:
    """Candidaturas encontradas no e-mail (IMAP ou pasta .eml), por ordem de chegada."""
    if c.get("pasta_eml"):
        cands = [candidatura_da_mensagem(f.read_bytes())
                 for f in sorted(Path(c["pasta_eml"]).expanduser().glob("*.eml"))]
        cands = [x for x in cands if x]
    else:
        cands = _de_imap(c)
    # primeiro as confirmações de envio, depois as respostas
    return sorted(cands, key=lambda x: (x["recebido_em"] or "", x["tipo"] == "recusada"))


def _vaga_para(con, cand: dict, cfg: dict) -> int:
    ref = con.execute("SELECT vaga_id FROM referencias WHERE fonte='linkedin' AND id_externo=?",
                      (cand["id_externo"],)).fetchone()
    if ref:
        return ref["vaga_id"]
    v = {"fonte": "linkedin", "id_externo": cand["id_externo"], "titulo": cand["titulo"],
         "empresa": cand["empresa"], "local": cand["local"], "modelo": cand["modelo"],
         "url": cand["url"], "descricao": "Candidatura feita no LinkedIn", "tags": [],
         "publicada_em": None}
    pontos, motivos = match.calcular(v, cfg["perfil"])
    vid, _ = db.registar_vaga(con, v, pontos, motivos, match.detetar_modelo(v),
                              cfg["pesquisa"].get("dias_republicacao", 7))
    return vid


def aplicar(con, cands: list[dict], cfg: dict) -> dict:
    """Regista as candidaturas e as recusas. Pode correr várias vezes sem duplicar."""
    r = {"enviadas": [], "encerradas": []}
    for cand in cands:
        vid = _vaga_para(con, cand, cfg)
        linha = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
        data_envio = cand["candidatada_em"] or cand["recebido_em"]
        if linha["etapa"] not in E.CANDIDATADA:
            db.mudar_etapa(con, vid, "aguardando_retorno", data=data_envio,
                           nota="candidatura enviada no LinkedIn (e-mail de confirmação)")
            r["enviadas"].append(vid)
            linha = con.execute("SELECT * FROM vagas WHERE id=?", (vid,)).fetchone()
        if cand["tipo"] == "recusada" and linha["etapa"] != "encerrada":
            db.mudar_etapa(con, vid, "encerrada", data=cand["recebido_em"] or data_envio,
                           com_retorno=True, nota="recusa recebida por e-mail do LinkedIn")
            r["encerradas"].append(vid)
    return r


def sincronizar(cfg: dict, con=None) -> dict:
    """Lê o e-mail e atualiza a base de dados."""
    c = dict(cfg["pesquisa"].get("linkedin_email") or {})
    proprio = con is None
    con = con or db.ligar(cfg["dados"]["base_dados"])
    try:
        r = aplicar(con, ler(c), cfg)
        con.commit()
        return r
    finally:
        if proprio:
            con.close()
