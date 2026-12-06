from src.relatorios import bot_interativo_gm as bot


def _ctx_base():
    return {
        "hora": "06/12/2026 13:20",
        "cota_cm": 79.0,
        "vz_cm_h": 0.0,
        "ts_leitura": "06/12 13:15",
        "previsoes_cm": {"1h": 1.0},
        "chuva_max_24h": 0.0,
        "estacoes": [{"nome": "São Ludgero (Médio Curso)", "ch1": 0.0, "ch24": 0.0, "rio_m": None}],
        "previsao_cidades": {
            "sao_ludgero": {
                "hoje": {"temp_min": 18, "temp_max": 28, "chuva": 0.0},
                "amanha": {"temp_min": 19, "temp_max": 27, "chuva": 8.7},
            }
        },
        "mare_m": 0.12,
        "vento_sul_kmh": 5.0,
        "evento_memoria": None,
        "alertas_locais": [],
    }


def test_comando_agora_formata_cota_em_cm_e_metros():
    resp = bot.responder_mensagem("/agora", ctx=_ctx_base())
    assert "79 cm (0.79 m)" in resp
    assert "estável" in resp
    assert "Defesa Civil 199" in resp


def test_pergunta_livre_injeta_destaque_de_sao_ludgero_no_prompt(monkeypatch):
    capturado = {}

    def _fake_llm(**kw):
        capturado["prompt"] = kw.get("prompt", "")
        return "Em São Ludgero o tempo segue firme hoje (18°C a 28°C, 0,0 mm) e o rio está estável em 0,79 m."

    monkeypatch.setattr(bot, "servidor_local_disponivel", lambda timeout=2.0: True)
    monkeypatch.setattr(bot, "consultar_llm_local", _fake_llm)
    resp = bot.responder_mensagem("Como está o clima em São Ludgero agora?", ctx=_ctx_base())
    assert "18°C a 28°C" in capturado["prompt"]
    assert "São Ludgero" in resp
