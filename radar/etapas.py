"""Etapas do processo de candidatura e regras associadas."""

# (código, rótulo, posição no funil)
ETAPAS = [
    ("nova", "Nova", 0),
    ("descartada", "Descartada", 0),
    ("a_candidatar", "A candidatar", 1),
    ("aguardando_retorno", "Aguardando retorno", 2),
    ("em_triagem", "Em triagem", 3),
    ("testes", "Testes e avaliações", 4),
    ("entrevista", "Entrevista", 5),
    ("proposta", "Proposta", 6),
    ("encerrada", "Encerrada", 7),
]

ROTULO = {c: r for c, r, _ in ETAPAS}
POSICAO = {c: p for c, _, p in ETAPAS}

# Etapas que aparecem no painel "Etapa atual"
FUNIL = ["a_candidatar", "aguardando_retorno", "em_triagem", "testes",
         "entrevista", "proposta", "encerrada"]

# A partir daqui considera-se que a candidatura foi enviada
CANDIDATADA = {"aguardando_retorno", "em_triagem", "testes", "entrevista",
               "proposta", "encerrada"}

# Processos ativos com avanço ("Em andamento": triagem ou etapa posterior)
EM_ANDAMENTO = {"em_triagem", "testes", "entrevista", "proposta"}

# "Avançaram": chegaram a teste, entrevista ou proposta
POSICAO_AVANCOU = POSICAO["testes"]


def validar(etapa: str) -> str:
    etapa = etapa.strip().lower().replace("-", "_").replace(" ", "_")
    if etapa not in ROTULO:
        raise ValueError(
            f"Etapa inválida: {etapa!r}. Opções: {', '.join(ROTULO)}")
    return etapa
