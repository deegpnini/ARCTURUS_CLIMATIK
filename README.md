# ARCTURUS CLIMATIK

Plataforma independente de monitoramento hidrológico e análise da Bacia do Rio
Tubarão, em Santa Catarina. Reúne observações, chuva, contexto territorial e
previsões para apoiar o acompanhamento técnico da bacia.

> **Limite institucional:** o ARCTURUS é uma ferramenta de apoio à decisão.
> Não substitui a Defesa Civil, os serviços oficiais de emergência, nem as
> orientações das autoridades.

## Escopo e princípio

O sistema combina coleta de dados hidrológicos e meteorológicos, persistência,
controles de qualidade e atualidade, painel, boletins e avaliação de modelos.
A ERAB (Captação de Água Bruta, Tubarão Saneamento) é a referência primária
configurada para a cota, com fontes de contingência descritas na documentação
operacional. O ciclo está agendado em intervalos de 15 minutos; isso não garante
que cada fonte publique uma leitura nova em todo ciclo nem que cada execução
termine com sucesso.

**Evidência primeiro:** mostre fonte, horário, qualidade e limitações. Dado
ausente ou desatualizado não deve ser interpretado como condição normal.
Resultados históricos e experimentais não são garantia de desempenho futuro.

## Produção (`v8`) e modo sombra

| Aspecto | Caminho operacional (`v8`) | Modelos e comparações em sombra |
|---|---|---|
| Uso | Baseline do fluxo operacional, junto das regras físicas e verificações de dados. | Avaliar previsões em paralelo e acumular evidência para calibração. |
| Exemplos | Pipeline de produção e boletim montados pelo ciclo. | `v11c`, Ridge e outros experimentos identificados como sombra. |
| Efeito humano | O boletim operacional pode ser enviado ao Telegram conforme dados, estado e cadência configurada. Não é um alerta oficial da Defesa Civil. | Não decide o boletim operacional nem deve ser apresentado como alerta oficial. |
| Promoção | Mudanças exigem revisão e validação próprias. | Resultados não promovem automaticamente um modelo no ciclo principal. |

A tabela descreve a separação de responsabilidades prevista no código; não
confirma que uma coleta, previsão ou mensagem específica ocorreu. Consulte
horários, logs e a qualidade dos dados antes de usar qualquer resultado.

## Como validar em 5 minutos

Na raiz do repositório, com o ambiente virtual instalado:

```bash
.venv/bin/python -m pytest -q
```

A suíte automatizada verifica os caminhos cobertos por testes locais; não
representa uma validação de evento hidrológico ao vivo. Em geral, os testes não
exigem credenciais de produção, não enviam mensagens e usam dependências
simuladas. Consulte [Operação](docs/OPERACAO.md) para detalhes, preparação do
ambiente e ressalvas.

Para abrir o painel manualmente no WSL:

```bash
.venv/bin/python app_dash.py
```

Depois acesse `http://localhost:8050`. O painel está configurado para escutar
em todas as interfaces; mantenha-o em rede confiável e não exponha essa porta
à internet. A operação real depende do PostgreSQL, das fontes disponíveis e da
configuração local. Nunca use um envio normal do boletim como teste: ele pode
publicar no chat configurado. As credenciais ficam no ambiente local, nunca no
Git.

## Estrutura do repositório

```text
.
├── app_dash.py, run_cycle.sh, boletim_telegram.py   # entradas operacionais
├── model_runner.py, backfill_y_true.py               # suporte ao ciclo
├── src/                                              # coleta, modelos e relatórios
├── scripts/                                          # ferramentas e legado
│   ├── legacy/                                       # scripts sem chamada ativa
│   └── local_tmp/                                    # itens locais ignorados
├── tests/                                            # testes automatizados
├── docs/                                             # operação, arquitetura e evidências
└── data/                                             # dados e artefatos locais/versionados
```

Permanecem na raiz os pontos de entrada e módulos auxiliares que ainda são
importados ou chamados. Scripts movidos para `scripts/legacy/` foram verificados
contra os entry points, `src/`, `tests/` e crontab; arquivos de apoio em
`scripts/local_tmp/` são locais e ignorados. Não altere caminhos operacionais
sem rever as referências e validar o ciclo.

## Documentação

- [Guia detalhado do operador e arquitetura](docs/OPERACAO.md)
- [Resultados, histórico de eventos e rastreabilidade](docs/RESULTADOS.md)
- [Arquitetura real do projeto](docs/ARQUITETURA_REAL_ARCTURUS.md)
- [Fontes de dados](docs/FONTES_DE_DADOS.md)
- [Protocolo de avaliação](docs/PROTOCOLO_AVALIACAO.md)
- [Guia PostgreSQL no WSL](docs/POSTGRES_SETUP.md)

Os documentos de resultados preservam análises feitas em datas específicas.
Leia-os como registros históricos, não como estado ao vivo. Falhas de fonte,
atrasos, divergências entre modelos e eventos ainda não avaliados devem
permanecer explícitos.

## Branches e colaboração

`main` é a referência estável do repositório; no inventário desta organização,
não havia branch `master`. Para cada mudança, atualize a referência, crie uma
branch curta, revise o diff e rode os testes antes de solicitar integração:

```bash
git switch main
git pull --ff-only origin main
git switch -c docs/descricao-curta
.venv/bin/python -m pytest -q
git status --short
git diff --check
```

Não inclua `.env`, credenciais, logs ou dados locais em commits. Mudanças em
coleta, banco, boletim ou agendamento precisam de revisão adicional e não devem
ser aplicadas diretamente à operação sem validar os caminhos afetados.
