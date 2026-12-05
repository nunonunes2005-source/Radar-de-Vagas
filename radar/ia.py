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
        anuncio = (f"Cargo: {vaga['titulo']}\nEmpresa: {vaga.get('empresa') or '—'}\n"
                   f"Local: {vaga.get('local') or '—'}\nModelo: {vaga.get('modelo') or '—'}\n\n"
                   f"{vaga.get('descricao') or '(sem descrição)'}")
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


def criar(cfg: dict) -> AvaliadorIA | None:
    ia = cfg.get("ia") or {}
    if not ia.get("ativo"):
        return None
    try:
        return AvaliadorIA(ia, Path(cfg["_caminho"]).resolve().parent)
    except Exception as exc:  # noqa: BLE001 - sem IA o radar continua com as regras
        log.warning("IA desativada nesta execução: %s", exc)
        return None
