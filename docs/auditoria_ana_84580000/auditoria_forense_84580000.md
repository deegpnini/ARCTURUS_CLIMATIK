# Auditoria Forense — Estação ANA 84580000 (Rio Tubarão)

- **Escopo:** 87 arquivos anuais brutos (`raw_84580000_1939.json` a `raw_84580000_2026.json`), totalizando 75.666 observações mensais/diárias.
- **Série saneada gerada:** `data/ana_84580000_saneada.parquet` (**31.026 dias**, `1939-05-26` a `2026-01-31`), com **30.215 dias `N2_CONSISTIDO`** e **811 dias `N1_BRUTO`** (pós `2023-11-20`).

## Principais Achados Forenses
1. **Registro `00:00:00`:** Em 99,96% das datas completas (7.882 de 7.885), o horário `00:00` representa a média aritmética das leituras convencionais (`07:00` e `17:00`), e não uma leitura instantânea noturna. Três anomalias pontuais no N1 (`2002-02-25` = 619 cm, `2006-04-06` = 484 cm, `2020-01-06` = 53,5 cm) foram corrigidas no N2.
2. **Ruptura de +100 cm (`1996-06-26` a `1997-12-31`):** 554 dias corridos com deslocamento sistemático de `+100 cm` aplicado na consistência de `2018-06-28` (`Status = 2`), retornando a `Delta = 0` exatamente em `1998-01-01` e validado contra 4 boletins de descarga de campo.
3. **Duplicidades e Troca de Sensor (`Tipo_Medicao_Cotas` 1 → 3):** Deduplicados objetos mensais repetidos em `2001`, `2007` e `2024` priorizando `Data_Ultima_Alteracao` mais recente e `nivelconsistencia = 2`.

## Contagem de Episódios Independentes (Série Saneada 1939–2026)
- `>= 145 cm`: 3.112 dias | **1.097 episódios**
- `>= 200 cm`: 1.355 dias | **679 episódios**
- `>= 300 cm`: 338 dias | **222 episódios**
- `>= 350 cm`: 185 dias | **120 episódios**
- `>= 450 cm`: 62 dias | **41 episódios**
