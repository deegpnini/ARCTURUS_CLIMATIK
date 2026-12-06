from src.relatorios import bot_interativo_gm as bot


def test_comando_agora_formata_cota_em_cm_e_metros():
    ctx = {
        "hora": "06/12/2026 13:05",
        "cota_cm": 79.0,
        "vz_cm_h": 0.0,
        "ts_leitura": "06/12 13:00",
        "previsoes_cm": {"1h": 1.0},
        "chuva_max_24h": 0.0,
        "estacoes": [("São Ludgero", 0.0)],
        "mare_m": None,
        "alertas_locais": [],
    }
    resp = bot.responder_mensagem("/agora", ctx=ctx)
    assert "79 cm (0.79 m)" in resp
    assert "estável" in resp
    assert "Defesa Civil 199" in resp


def test_pergunta_livre_usa_llm_local_com_fatos_reais(monkeypatch):
    ctx = {
        "hora": "06/12/2026 13:05",
        "cota_cm": 79.0,
        "vz_cm_h": 0.0,
        "ts_leitura": "06/12 13:00",
        "previsoes_cm": {},
        "chuva_max_24h": 0.0,
        "estacoes": [("São Ludgero", 0.0)],
        "mare_m": None,
        "alertas_locais": [],
    }
    monkeypatch.setattr(bot, "servidor_local_disponivel", lambda timeout=1.5: True)
    monkeypatch.setattr(bot, "consultar_llm_local", lambda **kw: "O rio está tranquilo em 0,79 m e sem chuva.")
    resp = bot.responder_mensagem("Como está o rio hoje?", ctx=ctx)
    assert "0,79 m" in resp
