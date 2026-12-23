# Radar de Vagas (Python)

Um agente pessoal de procura de emprego:

1. **Procura vagas todos os dias** (por exemplo às 08:00) em várias fontes públicas.
2. **Calcula o match** de cada vaga com o teu perfil (cargo, senioridade, competências, modelo de trabalho e localização) e explica porquê.
3. **Deteta duplicados e republicações**, e avisa se **já te candidataste** a essa vaga.
4. **Gera um relatório HTML** (e, se quiseres, envia-o por e-mail).
5. **Regista as candidaturas** numa "planilha" (SQLite, exportável/importável em CSV para Excel ou Sheets).
6. **Mostra um dashboard web** com candidaturas, retornos, funil por etapa e processos em destaque.

![Visão geral](exemplos/visao.png)
![Vagas](exemplos/vagas.png)

## Instalação

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m radar iniciar          # cria config.yaml — edita o teu perfil
```

## Experimentar já (dados fictícios)

```bash
python -m radar -c demo.yaml iniciar
python -m radar -c demo.yaml demo
python -m radar -c demo.yaml dashboard      # http://127.0.0.1:8000
```

## Uso diário

| Comando | O que faz |
|---|---|
| `python -m radar executar` | Procura vagas agora, atualiza a base e gera `relatorios/radar-AAAA-MM-DD_HHMM.html` |
| `python -m radar vagas --min 60` | Lista as vagas novas com match ≥ 60 |
| `python -m radar etapa 42 aguardando_retorno` | Marca que te candidataste à vaga #42 (a data é hoje; `--data 2026-11-20` para outra) |
| `python -m radar etapa 42 entrevista` | Avança no processo |
| `python -m radar etapa 42 encerrada --sem-retorno` | Encerra sem resposta da empresa |
| `python -m radar adicionar --titulo "Product Designer" --empresa X --url ... --etapa aguardando_retorno` | Regista uma vaga encontrada à mão (LinkedIn, Indeed, indicação) |
| `python -m radar verificar <url ou empresa cargo>` | "Já me candidatei a isto?" |
| `python -m radar candidaturas [--filtro follow_up]` | Relatório das candidaturas enviadas: dias de espera, respostas, follow-ups |
| `python -m radar exportar planilha.csv` / `importar planilha.csv` | Edita as candidaturas no Excel/Sheets e volta a importar |
| `python -m radar candidaturas-linkedin [--simular]` | Lê os e-mails do LinkedIn "a sua candidatura foi enviada" e as recusas, e atualiza as candidaturas (também corre em cada `executar`) |
| `python -m radar linkedin` | Mostra as vagas dos alertas do LinkedIn no teu e-mail (teste, não grava) |
| `python -m radar dashboard` | Abre o site de acompanhamento |
| `python -m radar agendar` | Fica a correr e executa o radar todos os dias à hora do config |

Etapas: `nova`, `descartada`, `a_candidatar`, `aguardando_retorno`, `em_triagem`, `testes`, `entrevista`, `proposta`, `encerrada`.

Tudo isto também se faz no dashboard (mudar etapa, notas, adicionar vaga, verificar, exportar CSV).

### Candidatar-me pelo dashboard

* **Candidatar-me ↗** (na lista de vagas e na página de cada vaga): abre o anúncio noutro separador para submeteres a candidatura no site da empresa e, no mesmo clique, regista a vaga como "Aguardando retorno" com a data de hoje. O envio em si continua a ser feito por ti: cada empresa usa o seu formulário e as plataformas não permitem candidaturas automáticas.
* **Candidaturas** (separador no topo): todas as vagas a que te candidataste, com a data de envio, os dias de espera, se houve resposta e quando, e o tempo médio de resposta. As que estão sem resposta há 14 dias ou mais aparecem marcadas para **follow-up** (muda o prazo em `candidaturas: dias_follow_up` no config). Os botões **Avançou**, **Recusa** e **Encerrar** registam a resposta num clique.
* **Carta de apresentação ✦** (na página da vaga, com a IA ligada): o Claude escreve uma carta à medida do anúncio a partir do teu `cv.md`, sem inventar experiência. Fica guardada na vaga, com um botão para copiar. Revê-a sempre antes de enviar.

### Agendar às 08:00 com o sistema (recomendado)

Linux/macOS (`crontab -e`):

```
0 8 * * * cd /caminho/radar-vagas && .venv/bin/python -m radar executar >> radar.log 2>&1
```

Windows: Agendador de Tarefas → ação `C:\caminho\radar-vagas\.venv\Scripts\python.exe -m radar executar`, "Iniciar em" a pasta do projeto.

### Agendar no GitHub Actions (sem o computador ligado)

O workflow `.github/workflows/radar-diario.yml` corre o radar todos os dias às 08:00 UTC (08:00 em Lisboa no inverno, 09:00 no verão). Também o podes correr à mão em **Actions → Radar diário → Run workflow**.

**Não precisa de segredos.** O relatório é publicado como uma *issue* do repositório, com a etiqueta `radar`. O GitHub avisa-te por e-mail e na app, e a issue do dia anterior é fechada automaticamente.

Para ajustar o perfil usado no Actions, edita `config.actions.yaml` diretamente no GitHub: abre o ficheiro, carrega no lápis ✏️ (*Edit this file*) e depois em **Commit changes**.

Como o repositório é **público**:
* o `config.actions.yaml` e as issues com o relatório são públicos: não ponhas lá e-mail, telefone nem morada;
* os registos do Actions só mostram totais (`--silencioso`);
* a base de dados fica na cache do Actions, não no repositório.

**Opcional (segredos):** se um dia quiseres o relatório por SMTP ou a avaliação com o Claude no Actions, cria em *Settings → Secrets and variables → Actions* os segredos `RADAR_CONFIG` (substitui o `config.actions.yaml`), `RADAR_SMTP_SENHA`, `RADAR_CV` e `ANTHROPIC_API_KEY`.

**Limitação:** a base de dados do Actions é separada da do teu computador. O Actions descobre vagas e deteta republicações, mas não sabe a que vagas te candidataste localmente. A cache do Actions apaga-se se o workflow não correr durante 7 dias.

## Como é calculado o match (0–100)

| Critério | Pontos |
|---|---|
| Cargo do título contém um dos `cargos_alvo` (parcial: até 25) | 40 |
| Competências encontradas no título/descrição/tags (5 ou mais = máximo) | 25 |
| Modelo de trabalho (remoto/híbrido/presencial) nas tuas preferências | 15 |
| Senioridade no título | 10 |
| Localização aceite (ou remoto global) | 10 |

Títulos com termos de `excluir` (ex.: júnior, estágio) são ignorados. Só vão para o relatório as vagas com match ≥ `match_minimo`.

### Match com o Claude (opcional)

As regras acima são rápidas e gratuitas, mas não "leem" a vaga. Se ativares a IA, o Claude compara cada vaga nova com o teu CV, como um recrutador faria na triagem, e devolve uma nota, um resumo, pontos fortes e lacunas. A nota da IA passa a ser o match principal; a das regras continua visível na página da vaga.

1. `pip install anthropic` (já está no `requirements.txt`).
2. Credenciais: `ant auth login` (ou define a variável `ANTHROPIC_API_KEY`). Se o Claude Code avisar que o teu `/login` expirou, corre `/login` antes de continuar.
3. Escreve o teu CV em texto ou Markdown num ficheiro `cv.md` ao lado do `config.yaml` (fica fora do Git).
4. No `config.yaml`, em `ia:`, põe `ativo: true`.

Para controlar o custo, só são avaliadas vagas **novas** com nota por regras ≥ `ia.minimo_regras`, até `ia.maximo_por_execucao` por dia; o CV vai em cache entre pedidos. Se a API falhar, o radar continua só com as regras.

## Fontes

| Fonte | Cobertura |
|---|---|
| Remotive, RemoteOK, Himalayas | Remotas internacionais |
| Arbeitnow | Europa |
| Landing.jobs | Tecnologia em Portugal e Europa |
| EURES | Portal europeu de emprego; em Portugal inclui as ofertas do IEFP (`pesquisa.eures_paises`) |
| Gupy | Brasil |
| RSS/Atom (`pesquisa.rss`) | Qualquer feed: job boards, páginas de carreira, alertas |
| Alertas do LinkedIn por e-mail (`pesquisa.linkedin_email`) | As vagas dos teus alertas do LinkedIn (ver abaixo) |
| JSON (`pesquisa.ficheiros_json`) | Vagas vindas de outros scripts ou exports |

**LinkedIn:** não tem API pública e proíbe scraping, mas os **alertas de vaga que chegam por e-mail** entram no radar (ver abaixo). Para vagas encontradas de outra forma (Indeed, indicação), usa `radar adicionar` ou o formulário no dashboard.

### Vagas dos alertas do LinkedIn (e-mail)

Cada alerta de vaga do LinkedIn traz até 6 vagas: título, empresa, local, modelo e o link. O radar lê esses e-mails por IMAP, junta as vagas às das outras fontes, calcula o match, deteta duplicados e diz se já te candidataste.

1. No Gmail, ativa a verificação em 2 passos e cria uma **app password** em <https://myaccount.google.com/apppasswords>. É uma senha de 16 letras só para o radar, que podes revogar quando quiseres.
2. Guarda-a numa variável de ambiente (nunca no config):
   * Windows (PowerShell): `setx RADAR_GMAIL_SENHA "abcdabcdabcdabcd"` e depois **abre um PowerShell novo**
   * Linux/macOS: `export RADAR_GMAIL_SENHA=abcdabcdabcdabcd`
3. No teu `config.yaml` (o do teu computador, que não vai para o GitHub):

   ```yaml
   pesquisa:
     linkedin_email:
       ativo: true
       utilizador: "o-teu-endereco@gmail.com"
       pasta: "[Mailbox]/Linkedin"   # a etiqueta onde ficam os alertas (ou INBOX)
       dias: 7
   ```
4. Testa: `python -m radar linkedin` mostra as vagas encontradas nos e-mails, sem gravar nada. Depois `python -m radar executar` junta-as ao radar.

Notas:
* Os alertas reencaminhados de outra conta (ex.: Hotmail → Gmail) também funcionam.
* O radar só lê os e-mails (modo de leitura): não os apaga nem os marca como lidos.
* No GitHub Actions esta fonte fica desligada, porque precisaria da senha como segredo do repositório.
* Sem senha: guarda os e-mails como `.eml` numa pasta e usa `pasta_eml: "C:/caminho/da/pasta"` em vez do IMAP.

Para acrescentar uma fonte, escreve em `radar/fontes.py` uma função que devolva dicionários com
`fonte, id_externo, titulo, empresa, local, modelo, url, descricao, tags, publicada_em` e regista-a em `FONTES`.

## Como funciona a deteção

* **Mesma vaga em sites diferentes:** a impressão digital (empresa + cargo, sem acentos, sufixos como "Lda"/"Ltda" nem marcas como "(Remoto)") junta-as numa só entrada.
* **Republicada:** reaparece depois de `dias_republicacao` dias sem ser vista, ou com uma data de publicação mais recente.
* **Já candidatado:** se uma vaga nova ou republicada corresponde a uma candidatura tua, aparece numa secção própria do relatório.

## Indicadores do dashboard

* **Candidaturas:** vagas em "Aguardando retorno" ou numa etapa posterior, com data de candidatura no mês escolhido.
* **Com retorno:** a empresa respondeu, seja porque avançou para triagem ou além, seja porque encerrou com resposta.
* **Avançaram:** chegaram a teste, entrevista ou proposta.
* **Em andamento:** estão agora em triagem, testes, entrevista ou proposta.

## E-mail diário

Em `config.yaml` define `relatorio.email.ativo: true`, preenche o servidor SMTP e define a senha na variável de ambiente indicada (`RADAR_SMTP_SENHA` por omissão). No Gmail, usa uma *app password*.

## Testes

```bash
pip install pytest && python -m pytest -q
```
