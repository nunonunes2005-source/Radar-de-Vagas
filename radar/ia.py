"""Avaliação de match com o Claude (opcional).

Compara a descrição de cada vaga com o teu CV e devolve uma nota de 0 a 100,
um resumo, pontos fortes e lacunas. Só é usada quando `ia.ativo: true` no
config e há credenciais da API (ANTHROPIC_API_KEY ou `ant auth login`).
Para poupar chamadas, só avalia vagas cuja nota por regras já passou de
`ia.minimo_regras`.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger("radar.ia")

ESQUEMA = {
    "type": "object",
    "properties": {
        "match": {"type": "integer", "description": "0 a 100"},
        "resumo": {"type": "string"},
        "pontos_fortes": {"type": "array", "items": {"type": "string"}},
        "lacunas": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["match", "resumo", "pontos_fortes", "lacunas"],
    "additionalProperties": False,
}

SISTEMA = """És um recrutador experiente que avalia o encaixe entre um candidato e uma vaga.
Recebes o CV/perfil do candidato e o anúncio. Avalia com realismo, como um recrutador faria
na triagem: senioridade, experiência pedida vs. demonstrada, competências, domínio/indústria,
idioma, modelo de trabalho e localização (inclui restrições de país ou fuso horário).
Escala do campo match: 85-100 encaixe forte; 65-84 bom com pequenas lacunas;
40-64 parcial; abaixo de 40 fraco ou com impedimento (ex.: país não elegível).
Escreve em português. "resumo": uma ou duas frases. "pontos_fortes" e "lacunas":
até 3 itens curtos cada, concretos e ligados ao anúncio."""


SISTEMA_CARTA = """Escreves cartas de apresentação para candidaturas a emprego, em nome do candidato
cujo CV recebes. Regras:
- Escreve na língua do anúncio (português de Portugal se o anúncio estiver em português).
- 180 a 260 palavras, 3 ou 4 parágrafos, tom profissional e direto, sem frases feitas.
- Liga 2 ou 3 requisitos concretos do anúncio a experiência real do CV, com exemplos.
- Nunca inventes experiência, empresas, certificações ou números que não estejam no CV.
  Se o anúncio pede algo que o CV não mostra, não o afirmes; podes referir vontade de aprender.
- Começa pela saudação (ex.: "Caro/a responsável de recrutamento,") e termina com a
  despedida e o nome do candidato tal como aparece no CV.
- Devolve só o texto da carta, sem títulos nem comentários."""


def _anuncio(vaga: dict) -> str:
    return (f"Cargo: {vaga['titulo']}\nEmpresa: {vaga.get('empresa') or '—'}\n"
            f"Local: {vaga.get('local') or '—'}\nModelo: {vaga.get('modelo') or '—'}\n\n"
            f"{vaga.get('descricao') or '(sem descrição)'}")


class AvaliadorIA:
    def __init__(self, cfg_ia: dict, base: Path):
        import anthropic  # só é necessário quando a IA está ativa

        cv = Path(cfg_ia.get("cv") or "cv.md")
        cv = cv if cv.is_absolute() else base / cv
        if not cv.exists():
            raise FileNotFoundError(f"CV não encontrado: {cv} (define ia.cv no config)")
        self.cv = cv.read_text(encoding="utf-8")
        self.modelo = cfg_ia.get("modelo", "claude-opus-5-5")
        self.esforco = cfg_ia.get("esforco", "medium")
        self.anthropic = anthropic
        self.desligado = False
        self.cliente = anthropic.Anthropic()
        # O CV vai no system com cache: é igual em todas as chamadas do dia.
        self.sistema = [
            {"type": "text", "text": SISTEMA},
            {"type": "text", "text": f"<cv>\n{self.cv}\n</cv>",
             "cache_control": {"type": "ephemeral"}},
        ]

    def avaliar(self, vaga: dict) -> dict | None:
        anuncio = _anuncio(vaga)
        try:
            resp = self.cliente.beta.messages.create(
                model=self.modelo,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=self.sistema,
                output_config={"effort": self.esforco,
                               "format": {"type": "json_schema", "schema": ESQUEMA}},
                messages=[{"role": "user", "content": f"<anuncio>\n{anuncio}\n</anuncio>"}],
            )
        except self.anthropic.AuthenticationError:
            log.warning("Credenciais da API do Claude inválidas; IA desligada nesta execução")
            self.desligado = True
            return None
        except self.anthropic.RateLimitError:
            log.warning("Limite de pedidos atingido; vaga %s fica só com a nota por regras",
                        vaga.get("titulo"))
            return None
        except self.anthropic.APIStatusError as exc:
            log.warning("Erro da API (%s) na vaga %s", exc.status_code, vaga.get("titulo"))
            return None
        except self.anthropic.APIConnectionError:
            log.warning("Sem ligação à API do Claude")
            return None

        if resp.stop_reason == "refusal":
            log.warning("Pedido recusado na vaga %s", vaga.get("titulo"))
            return None
        if resp.stop_reason == "max_tokens":
            log.warning("Resposta cortada na vaga %s", vaga.get("titulo"))
            return None
        texto = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            dados = json.loads(texto)
        except json.JSONDecodeError:
            log.warning("Resposta inválida na vaga %s", vaga.get("titulo"))
            return None
        dados["match"] = max(0, min(100, int(dados["match"])))
        return dados


    def gerar_carta(self, vaga: dict) -> str:
        """Carta de apresentação à medida da vaga. Lança RuntimeError com o motivo se falhar."""
        try:
            resp = self.cliente.beta.messages.create(
                model=self.modelo,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=[{"type": "text", "text": SISTEMA_CARTA},
                        {"type": "text", "text": f"<cv>\n{self.cv}\n</cv>",
                         "cache_control": {"type": "ephemeral"}}],
                output_config={"effort": self.esforco},
                messages=[{"role": "user",
                           "content": f"<anuncio>\n{_anuncio(vaga)}\n</anuncio>"}],
            )
        except self.anthropic.AuthenticationError as exc:
            raise RuntimeError("credenciais da API do Claude inválidas") from exc
        except self.anthropic.RateLimitError as exc:
            raise RuntimeError("limite de pedidos atingido; tenta daqui a pouco") from exc
        except self.anthropic.APIStatusError as exc:
            raise RuntimeError(f"erro da API ({exc.status_code})") from exc
        except self.anthropic.APIConnectionError as exc:
            raise RuntimeError("sem ligação à API do Claude") from exc
        if resp.stop_reason == "refusal":
            raise RuntimeError("o pedido foi recusado")
        texto = "\n".join(b.text for b in resp.content if b.type == "text").strip()
        if not texto:
            raise RuntimeError("resposta vazia")
        return texto


def para_cartas(cfg: dict) -> AvaliadorIA:
    """Avaliador para o dashboard; lança RuntimeError com instruções se não der."""
    ia = cfg.get("ia") or {}
    if not ia.get("ativo"):
        raise RuntimeError("a IA está desligada: põe ia.ativo: true no config.yaml e cria o cv.md")
    try:
        return AvaliadorIA(ia, Path(cfg["_caminho"]).resolve().parent)
    except ModuleNotFoundError as exc:
        raise RuntimeError("falta instalar o pacote anthropic (pip install anthropic)") from exc
    except FileNotFoundError as exc:
        raise RuntimeError(str(exc)) from exc


def criar(cfg: dict) -> AvaliadorIA | None:
    ia = cfg.get("ia") or {}
    if not ia.get("ativo"):
        return None
    try:
        return AvaliadorIA(ia, Path(cfg["_caminho"]).resolve().parent)
    except Exception as exc:  # noqa: BLE001 - sem IA o radar continua com as regras
        log.warning("IA desativada nesta execução: %s", exc)
        return None
