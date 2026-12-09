# Resultados e Rastreabilidade — ARCTURUS CLIMATIK

Atualizado em: `2026-11-27 19:14:04 -0300` | Commit de referência: `a97f950`

> Nota metodológica: `cota_altimetrica_m` e `rio_m` permanecem fora de cálculos hidrológicos e sem equivalência assumida como nível d'água até confirmação oficial da coluna na fonte.

## 1. Hashes SHA-256 dos Dados de Entrada (prefixo 16 hex)

| Arquivo de entrada | SHA-256 (16 hex) |
|---|---|
| `data/historico_defesacivil_bacia.jsonl` | `8494fcdb474d2826` |
| `data/ana_longa84580000.csv` | `4c9b14a42cb42528` |

## 2. Registros de Medição e Validação

| Métrica / Resultado | Valor reportado | Script | Commit | Entrada (hash 16 hex) |
|---|---|---|---|---|
| Suíte de testes automatizados (`pytest`) | `75 passed, 0 failed` | `tests/test_model_runner_freshness.py` (75 testes) | `a97f950` | `n/a (testes unitários/integração)` |
| Lag até o pico — mediana `DCSC-00122` | `15.3 h` | `src/analise/lag_chuva_para_erab.py` | `a97f950` | `8494fcdb474d2826` |
| Lag até o pico — mediana `DCSC-00151` | `18.1 h` | `src/analise/lag_chuva_para_erab.py` | `a97f950` | `8494fcdb474d2826` |
| Lag até o pico — mediana `DCSC-00048` | `22.8 h` | `src/analise/lag_chuva_para_erab.py` | `a97f950` | `8494fcdb474d2826` |
| Lag até o pico — mediana `DCSC-00046` / `00054` / `00075` | `28.7 h` | `src/analise/lag_chuva_para_erab.py` | `a97f950` | `8494fcdb474d2826` |
| Correlação Orleans (`15969` h) vs. `84580000` (`29479` h) | `Sem sobreposicao suficiente` | `src/analise/lag_montante_84580000.py` | `a97f950` | `4c9b14a42cb42528` |

### Experimento `EXP_PESADO` (isolado em `/tmp/treino_exp_v8`, não promovido — `2026-11-27 19:34:44 -0300`)
- Hashes de entrada: `dataset_1h_com_montante.csv` = `5457c40d45f404b4` | `chuva_bacia_openmeteo.csv` = `07692f672d62beba`
- `1h` (iter=440, n_teste=24953): v8 MAE/RMSE/subida = `1.50` / `3.04` / `10.97` vs. EXP MAE/RMSE/subida = `1.52` / `3.01` / `10.76` | commit `0098551`
- `3h` (iter=132, n_teste=24033): v8 MAE/RMSE/subida = `4.46` / `8.52` / `29.07` vs. EXP MAE/RMSE/subida = `4.41` / `8.45` / `28.71` | commit `0098551`
- `6h` (iter=111, n_teste=23448): v8 MAE/RMSE/subida = `7.33` / `14.30` / `50.20` vs. EXP MAE/RMSE/subida = `7.26` / `14.37` / `50.67` | commit `0098551`

---

## Histórico preservado do README anterior

### Histórico de eventos auditados

Os resultados de eventos abaixo são análises históricas de um conjunto limitado
de casos. Não descrevem a execução atual do ciclo nem devem ser interpretados
como garantia operacional ou validação definitiva de um modelo.

---
## Histórico: análise do lag chuva-rio na Bacia do Tubarão (08/11/2026)

Medimos o lag (tempo entre o pico da chuva na cabeceira e o pico da cota em Tubarão) para 5 eventos:

| Evento | Pico da Chuva | Lag (h) |
|--------|---------------|---------|
| 27/10 11:30 | 26/10 13:00 | 33.7 |
| 30/10 16:45 | 29/10 21:00 | 31.0 |
| 03/11 17:45 | 03/11 13:00 | 16.0 |
| **04/11 08:30** | **04/11 07:00** | **13.5** |
| 07/11 21:30 | 07/11 12:00 | 16.0 |

**Leitura limitada da amostra:** Os cinco eventos mostram lags entre 13,5 e
33,7 horas. A variação observada requer mais eventos antes de propor um lag
fixo; esta amostra, isoladamente, não comprova que um modelo seja superior ou
fisicamente correto em produção.

**Próximo passo registrado à época:** acumular e analisar novos eventos para
refinar essa hipótese.

---

## Registro histórico de configuração e resultados (14/11/2026)

Esta seção preserva um retrato documentado naquela data. Métricas, previsões e
descrições de interface abaixo não são telemetria ao vivo nem confirmação do
estado operacional atual; consulte a crontab e os logs para verificar a
operação.

### 1. Cadência Adaptativa do Boletim (Telegram)
O boletim agora envia mensagens **conforme o estado do rio**:
- **NORMAL** (cota ≤ 100 cm, chuva ≤ 5 mm, vz ≤ 1 cm/h): **60 min**
- **ATENÇÃO** (cota ≤ 200 cm, chuva ≤ 20 mm, vz ≤ 5 cm/h): **30 min**
- **ALERTA** (cota ≤ 300 cm, chuva ≤ 50 mm, vz ≤ 10 cm/h): **15 min**
- **EXTREMO** (acima disso): **5 min**
- **Piora de estado:** envia **na hora** (não espera a cadência).

### 2. Coleta Tripla de Chuva (ECMWF + GFS + UKMO)
O ARCTURUS coleta a previsão de chuva de **três fontes independentes** via Open-Meteo:
- **ECMWF** (europeu), **GFS** (americano), **UKMO** (britânico).
- Calcula a **divergência** (total e horária máxima) e a **confiança** (ALTA/MÉDIA/BAIXA).
- O pior caso é usado no alerta (conservador).

### 3. Mapa da Bacia (19 cidades)
O dashboard (`app_dash.py`) tem um mapa interativo com as **19 cidades da bacia**:
- **Cores por risco de chuva** (verde, amarelo, laranja, vermelho).
- **Datas explícitas** no popup (hoje, amanhã, depois).
- **Previsão do tempo** para cada cidade.

### 4. Modelo v11c (LightGBM + Chuva Futura) em Modo Sombra
O **v11c** foi treinado com **2 anos de dados da ANA** (2024-2026) + **87 anos de climatologia** (1939-2026) + **chuva futura proxy** (com ruído controlado). Resultados:
- **RMSE: 29.01 cm** (vs 38.16 cm da persistência).
- **Ganho: +23.97%** vs persistência.
- **Estável** em 3 folds temporais (+4.81%, +4.57%, +20.02%).
- **Bom nas cheias** (+27.68% vs persistência).
- **Sem vazamento** (auditado).
- **Em modo sombra** (logando predições, sem alertar).

### 5. Dashboard Interativo
- **Cota do rio** (ERAB/Saneamento) em tempo real.
- **Chuva da bacia** (Open-Meteo) com 3 fontes.
- **Previsão do tempo** para 19 cidades.
- **Mapa interativo** com traçado do rio (em desenvolvimento).

---

## Registro histórico do modelo e do pipeline (14/11/2026)

### 1. v11c em Modo Sombra (LightGBM + Chuva Prevista)
- **Modelo:** LightGBM (alvo = delta de cota D+1).
- **Dataset:** 14.938 registros (1980-2024), chuva observada (Zenodo) + cota (ANA) + ensemble (Open-Meteo).
- **Resultado no teste (2021-2024):**
  - **Regime normal:** RMSE=46,90 cm, MAE=22,27 cm, **Ganho=+4,96%** vs persistência.
  - **Regime de cheia (p90=156 cm):** RMSE=102,77 cm, MAE=62,25 cm, **Ganho=+11,24%** vs persistência.
  - **IC 95% do ganho:** normal [+3,02%, +6,91%], cheia [+6,94%, +19,24%] → **não inclui 0** (significativo).
- **Status:** em **modo sombra** (logando previsões, sem alertar a população).
- **Limitação:** RMSE de 1 m nas cheias (alto para EWS). Precisa de mais eventos de cheia.

### 2. Pipeline Automatizado (cron)
- **Todos os dias às 06:00**, o pipeline roda:
  1. Acumula a previsão na sombra (`log_previsoes_sombra.csv`).
  2. Audita o v8 (baseline).
  3. Revisa as features de chuva (acumulados ponderados).
  4. Re-treina o v11c.
  5. Avalia o gatilho de promoção.
- **Log:** `~/projetos/arcturus_coleta/data/pipeline_log.txt`.

### 3. Coleta Tripla de Chuva (ECMWF + GFS + UKMO)
- **Fontes:** ECMWF (europeu), GFS (americano), UKMO (britânico).
- **Divergência:** total e horária máxima.
- **Confiança:** ALTA/MÉDIA/BAIXA.
- **Ensemble:** 50 membros do ECMWF (incerteza).

### 4. Cadência Adaptativa do Boletim (Telegram)
- **NORMAL** (cota ≤ 100 cm, chuva ≤ 5 mm, vz ≤ 1 cm/h): **60 min**.
- **ATENÇÃO** (cota ≤ 200 cm, chuva ≤ 20 mm, vz ≤ 5 cm/h): **30 min**.
- **ALERTA** (cota ≤ 300 cm, chuva ≤ 50 mm, vz ≤ 10 cm/h): **15 min**.
- **EXTREMO** (acima disso): **5 min**.
- **Piora de estado:** envia **na hora**.

### 5. Dashboard Interativo
- **Cota do rio** (ERAB/Saneamento) em tempo real.
- **Chuva da bacia** (Open-Meteo) com 3 fontes.
- **Previsão do tempo** para 19 cidades.
- **Mapa interativo** com cores por risco de chuva.

### 6. Repositório
Os itens sobre organização do repositório e dependências eram uma anotação
daquele registro, não uma verificação do estado atual. O estado versionado atual
deve ser conferido pelo Git e pelos testes automatizados.

---

## Pendências registradas em 14/11/2026 (histórico)

| Item | Prioridade | Status |
|---|---|---|
| **Acumular eventos de cheia** (El Niño) | 🟢 Alta | Aguardando |
| **Reduzir RMSE de 1 m nas cheias** | 🟢 Alta | Pendente |
| **Auditar o v8** com a mesma régua do v11c | 🟡 Média | Pendente |
| **Buscar reforecast histórico** (ECMWF/GFS) | 🟡 Média | Pendente |
| **Rotacionar credenciais** (ANA_SENHA, TRINITY_TOKEN) | 🟡 Baixa | Pendente |
| **Health check** (verificar se voltou a logar) | 🟡 Baixa | Pendente |

---

O agendamento atual observado e os pontos de entrada da operação estão
descritos em [Operação contínua configurada](#operação-contínua-configurada).
Esta documentação não confirma o sucesso de uma execução em particular; para
isso, consulte os health checks e logs operacionais.
