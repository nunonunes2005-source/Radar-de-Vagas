"""Vagas dos alertas de vaga do LinkedIn que chegam por e-mail.

O LinkedIn não tem API pública de pesquisa, mas os alertas de vaga trazem, em
cada e-mail, até 6 vagas com título, empresa, local, modelo e o link
`linkedin.com/jobs/view/<id>`. Este módulo lê esses e-mails:

* por IMAP (ex.: Gmail com uma *app password*), numa pasta/etiqueta;
* ou de uma pasta com ficheiros .eml (guardados à mão a partir do cliente de e-mail).

Funciona com os alertas diretos (jobalerts-noreply@linkedin.com) e com os que
são reencaminhados de outra conta (FW:), em português ou inglês.
"""
from __future__ import annotations

import email
import email.policy
import html
import imaplib
import logging
import os
import re
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path

log = logging.getLogger("radar.linkedin")

_URL_VAGA = re.compile(r"https?://[a-z.]*linkedin\.com/(?:comm/)?jobs/view/(\d+)", re.I)
# "Título <https://www.linkedin.com/comm/jobs/view/123/...>"
_LINHA_TITULO = re.compile(r"^(?![\[<])(?P<titulo>.+?)\s*<(?P<url>https?://[^>\s]*"
                           r"linkedin\.com/(?:comm/)?jobs/view/(?P<id>\d+)[^>\s]*)>")
# "[Empresa] <https://...jobs/view/123...>" (logótipo da empresa)
_LINHA_LOGO = re.compile(r"^\[(?P<empresa>[^\]]+)\]\s*<[^>]*jobs/view/(?P<id>\d+)")
_MODELO = {"remoto": "remoto", "remote": "remoto", "híbrido": "hibrido", "hibrido": "hibrido",
           "hybrid": "hibrido", "presencial": "presencial", "on-site": "presencial",
           "no local": "presencial"}
_LOCAL_MODELO = re.compile(r"^(?P<local>.*?)\s*\((?P<modelo>[^()]+)\)\s*$")
_ALERTA = re.compile(r"(?:alerta de|alert for)\s*[“\"'](?P<nome>[^”\"']+)[”\"']", re.I)
_SALARIO = re.compile(r"[€£$]\s?[\d.,]+\s?(?:mil|k)?\s?[-–]\s?[€£$]?\s?[\d.,]+\s?(?:mil|k)?"
                      r"[^\n]*(?:ano|mês|mes|year|month|hora|hour)", re.I)
_MESES_IMAP = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
               "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
_BLOCOS = {"p", "div", "br", "tr", "table", "td", "li", "h1", "h2", "h3", "h4", "h5", "h6"}


class _HtmlParaTexto(HTMLParser):
    """Converte o HTML do alerta num texto ao estilo do text/plain do LinkedIn:
    ligações como `texto <url>`, imagens como `[alt]`, blocos em linhas."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.partes: list[str] = []
        self.links: list[tuple[str, int]] = []  # (href, índice onde o texto começa)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in _BLOCOS:
            self.partes.append("\n")
        elif tag == "a":
            self.links.append((a.get("href") or "", len(self.partes)))
        elif tag == "img" and a.get("alt"):
            self.partes.append(f"[{a['alt']}]")

    def handle_endtag(self, tag):
        if tag == "a" and self.links:
            href, _ = self.links.pop()
            if href:
                self.partes.append(f" <{href}>")
        elif tag in _BLOCOS:
            self.partes.append("\n")

    def handle_data(self, data):
        self.partes.append(data)

    def texto(self) -> str:
        linhas = (re.sub(r"[ \t\r\f\v ͏]+", " ", ln).strip()
                  for ln in "".join(self.partes).split("\n"))
        return "\n".join(linhas)


def html_para_texto(conteudo: str) -> str:
    p = _HtmlParaTexto()
    p.feed(conteudo)
    p.close()
    return p.texto()


def _modelo_e_local(texto: str) -> tuple[str, str]:
    m = _LOCAL_MODELO.match(texto)
    if m and m.group("modelo").strip().lower() in _MODELO:
        return m.group("local").strip(), _MODELO[m.group("modelo").strip().lower()]
    return texto.strip(), ""


def vagas_do_texto(texto: str, recebido_em: str | None = None,
                   pais: str = "") -> list[dict]:
    """Extrai as vagas do corpo (texto) de um alerta do LinkedIn."""
    alerta = _ALERTA.search(texto)
    nome_alerta = alerta.group("nome").strip() if alerta else ""
    linhas = [ln.strip() for ln in texto.splitlines()]
    logos: dict[str, str] = {}
    vagas: dict[str, dict] = {}
    for i, linha in enumerate(linhas):
        m = _LINHA_LOGO.match(linha)
        if m:
            logos.setdefault(m.group("id"), m.group("empresa").strip())
            continue
        m = _LINHA_TITULO.match(linha)
        if not m or m.group("id") in vagas:
            continue
        jid = m.group("id")
        titulo = html.unescape(m.group("titulo")).strip()
        if not titulo or titulo.startswith("http"):
            continue
        empresa, local, modelo, extra = logos.get(jid, ""), "", "", []
        # a seguir ao título: "Empresa · Local (Modelo)" e, às vezes, o salário
        for seguinte in linhas[i + 1:i + 8]:
            if not seguinte or seguinte.startswith(("[", "<")):
                continue
            if _URL_VAGA.search(seguinte):
                break
            if " · " in seguinte and not local:
                emp, _, resto = seguinte.partition(" · ")
                empresa = emp.strip() or empresa
                local, modelo = _modelo_e_local(resto)
            elif _SALARIO.search(seguinte):
                extra.append(seguinte)
        if pais and local and pais.lower() not in local.lower():
            local = f"{local}, {pais}"
        descricao = " · ".join(filter(None, [
            f"Alerta do LinkedIn: {nome_alerta}" if nome_alerta else "Alerta do LinkedIn",
            *extra]))
        vagas[jid] = {
            "fonte": "linkedin", "id_externo": jid, "titulo": titulo, "empresa": empresa,
            "local": local or pais, "modelo": modelo or None,
            "url": f"https://www.linkedin.com/jobs/view/{jid}/",
            "descricao": descricao, "tags": [nome_alerta] if nome_alerta else [],
            "publicada_em": recebido_em,
        }
    return list(vagas.values())


def _corpo(msg: email.message.Message) -> str:
    texto = html_ = ""
    for parte in msg.walk():
        if parte.is_multipart() or parte.get_content_disposition() == "attachment":
            continue
        tipo = parte.get_content_type()
        try:
            conteudo = parte.get_content()
        except (LookupError, ValueError):
            conteudo = (parte.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if tipo == "text/plain" and not texto:
            texto = conteudo
        elif tipo == "text/html" and not html_:
            html_ = conteudo
    # o text/plain do LinkedIn já traz `título <url>`; se não trouxer ligações, usa o HTML
    if texto and _URL_VAGA.search(texto):
        return texto
    return html_para_texto(html_) if html_ else texto


def vagas_da_mensagem(dados: bytes, pais: str = "") -> list[dict]:
    msg = email.message_from_bytes(dados, policy=email.policy.default)
    recebido = None
    try:
        recebido = parsedate_to_datetime(msg["Date"]).date().isoformat()
    except (TypeError, ValueError):
        pass
    return vagas_do_texto(_corpo(msg), recebido, pais)


def _de_eml(pasta: str, pais: str) -> list[dict]:
    vagas = []
    for f in sorted(Path(pasta).expanduser().glob("*.eml")):
        vagas += vagas_da_mensagem(f.read_bytes(), pais)
    return vagas


def _de_imap(c: dict, pais: str) -> list[dict]:
    utilizador = c.get("utilizador") or os.environ.get("RADAR_GMAIL_UTILIZADOR", "")
    senha = os.environ.get(c.get("senha_env") or "RADAR_GMAIL_SENHA", "")
    if not utilizador or not senha:
        raise RuntimeError(
            "falta o utilizador ou a senha do e-mail: define pesquisa.linkedin_email.utilizador "
            f"e a variável de ambiente {c.get('senha_env') or 'RADAR_GMAIL_SENHA'}")
    d = date.today() - timedelta(days=int(c.get("dias") or 7))
    desde = f"{d.day:02d}-{_MESES_IMAP[d.month - 1]}-{d.year}"  # IMAP pede meses em inglês
    pasta = c.get("pasta") or "INBOX"
    vagas = []
    with imaplib.IMAP4_SSL(c.get("servidor") or "imap.gmail.com",
                           int(c.get("porta") or 993)) as imap:
        imap.login(utilizador, senha)
        estado, _ = imap.select(f'"{pasta}"', readonly=True)
        if estado != "OK":
            raise RuntimeError(f"pasta/etiqueta “{pasta}” não encontrada no e-mail")
        # a pasta/etiqueta já filtra os alertas; e-mails sem vagas do LinkedIn dão 0 vagas
        estado, ids = imap.search(None, f"(SINCE {desde})")
        if estado != "OK":
            raise RuntimeError("a pesquisa no e-mail falhou")
        for num in (ids[0] or b"").split():
            estado, partes = imap.fetch(num, "(BODY.PEEK[])")
            if estado == "OK" and partes and isinstance(partes[0], tuple):
                vagas += vagas_da_mensagem(partes[0][1], pais)
    return vagas


def linkedin_email(c: dict) -> list[dict]:
    """Fonte do radar: vagas de alertas do LinkedIn recebidos por e-mail."""
    pais = c.get("pais") or ""
    vagas = _de_eml(c["pasta_eml"], pais) if c.get("pasta_eml") else _de_imap(c, pais)
    unicas: dict[str, dict] = {}
    for v in vagas:  # o mesmo emprego aparece em vários alertas: fica o mais recente
        atual = unicas.get(v["id_externo"])
        if atual is None or (v["publicada_em"] or "") > (atual["publicada_em"] or ""):
            unicas[v["id_externo"]] = v
    return list(unicas.values())
