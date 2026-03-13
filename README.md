# Jobot — Catho Job Monitor

Sistema automatizado de monitoramento de vagas da [Catho](https://www.catho.com.br) com análise inteligente por IA, filtros automáticos e notificações via Discord.

## Como funciona

O Jobot roda em ciclos periódicos (padrão: 10 min) e executa o seguinte pipeline:

```
Busca na Catho API → Pré-filtros automáticos → Análise por IA → Notificação no Discord
```

### Pipeline completo

1. **Busca** — Consulta a API da Catho com os termos de busca configurados, varrendo todas as páginas e deduplicando resultados
2. **Sync** — Atualiza o status de candidatura das vagas já conhecidas e gera feedback positivo automático quando detecta que o usuário se candidatou a uma vaga bem avaliada
3. **Pré-filtros** — Descarta vagas antes da análise por IA (economia de créditos):
   - **Blacklist de título** — Palavras configuráveis em `config/title_blacklist.json`
   - **Escala 6x1** — Regex detecta escalas de sábado obrigatório
   - **Contrato temporário** — Filtra regime de contrato temporário
   - **Distância** — Calcula tempo de deslocamento via Google Maps (limite configurável)
4. **Análise por IA** — Avalia cada vaga contra o perfil do candidato usando a OpenAI, retornando score (0-100), avaliação textual e flag `boa_vaga`
5. **Respostas automáticas** — Para vagas boas que possuem perguntas, gera respostas via IA
6. **Notificação** — Envia alerta no Discord com embed detalhado para vagas com score ≥ 50
7. **Resumo** — Envia resumo do ciclo no Discord com contadores de cada etapa

### Sistema de feedback com auto-refinamento

O dashboard permite marcar avaliações como corretas ou incorretas. Ao registrar um feedback negativo:

- A IA (GPT-5.4) reescreve automaticamente o prompt de avaliação incorporando os aprendizados
- A blacklist de títulos é atualizada automaticamente com novas palavras identificadas nos feedbacks

Isso cria um **loop de melhoria contínua** onde o sistema aprende com os erros.

## Estrutura do projeto

```
jobot/
├── main.py                  # Entry point, scheduler
├── dashboard.py             # Interface web (Streamlit)
├── ai/
│   ├── job_evaluator.py     # Avaliação por IA + refinamento de prompt
│   ├── job_analyzer.py      # Montagem de mensagens para a IA
│   └── answer_generator.py  # Geração de respostas para perguntas
├── auth/
│   └── catho_auth.py        # Autenticação JWT na Catho
├── config/
│   ├── settings.py          # Configurações (.env)
│   ├── candidate_profile.json  # Perfil do candidato
│   ├── curriculo.md         # Currículo em texto
│   └── title_blacklist.json # Blacklist de palavras no título
├── database/
│   ├── db.py                # SQLite: schema, queries, feedback
│   └── models.py            # Modelos Pydantic
├── notifier/
│   └── discord_notifier.py  # Alertas e resumos via webhook
├── prompts/
│   ├── assistant_instructions.txt  # Prompt de avaliação (auto-refinado)
│   └── job_message_template.txt    # Template de mensagem
├── scraper/
│   └── catho_api.py         # Cliente da API Catho
└── services/
    ├── job_pipeline.py      # Orquestração do pipeline
    └── distance_service.py  # Integração Google Maps
```

## Setup

### Pré-requisitos

- Python 3.11+
- Conta na Catho com token JWT (`cactk` cookie)
- API key da OpenAI
- Webhook do Discord (opcional)
- API key do Google Maps (opcional, para filtro de distância)

### Instalação

```bash
pip install -r requirements.txt
```

### Configuração

Crie um arquivo `.env` na raiz:

```env
# Catho (obrigatório)
CATHO_EMAIL=seu@email.com
CATHO_PASSWORD=sua_senha
CATHO_TOKEN=jwt_do_cookie_cactk
CATHO_USER_ID=id_do_cookie_ckid
CATHO_SEARCH_SLUGS=recepcionista,atendimento
CATHO_SEARCH_DISTANCE=50
CATHO_SEARCH_LAST_DAYS=0

# OpenAI (obrigatório)
OPENAI_API_KEY=sk-...

# Discord (opcional)
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/...

# Google Maps (opcional)
GOOGLE_MAPS_API_KEY=...
CANDIDATE_ORIGIN=Vila Mara, São Paulo, SP, Brasil
MAX_TRANSIT_MINUTES=90

# Scheduler
SCRAPER_INTERVAL_MINUTES=10
```

Configure o perfil do candidato em `config/candidate_profile.json` e o currículo em `config/curriculo.md`.

### Execução

```bash
# Monitor contínuo
python main.py

# Dashboard web
streamlit run dashboard.py
```

## Tecnologias

- **OpenAI Responses API** — Avaliação de vagas (gpt-5-mini) e refinamento de prompt (gpt-5.4)
- **Streamlit** — Dashboard interativo
- **SQLite** — Persistência local
- **httpx** — Requisições HTTP
- **Google Maps API** — Cálculo de tempo de deslocamento
- **Discord Webhooks** — Notificações em tempo real
- **Pydantic** — Validação de dados
- **schedule** — Agendamento de ciclos
