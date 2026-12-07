from datetime import datetime
from src.relatorios.avisos_nivel import classificar_avisos

AGORA = datetime(2026, 12, 7, 17, 21)


def _av(sev, ini, fim, mesos):
    return {"evento": "Tempestade", "severidade": sev, "inicio": ini, "fim": fim,
            "regioes": [{"uf": "SC", "mesorregiao": m} for m in mesos]}


def test_amarelo_hoje_nao_eleva_para_laranja():
    avs = [_av("Perigo Potencial", "2026-12-07 00:00:00.0", "2026-12-07 23:59:00.0", ["Sul Catarinense"])]
    vig, prox, nmax, ign = classificar_avisos(avs, ["Sul Catarinense"], AGORA)
    assert nmax == 1 and len(vig) == 1 and not prox


def test_laranja_futuro_vai_para_proximos():
    avs = [_av("Perigo", "2026-12-09 00:00:00.0", "2026-12-09 23:59:00.0", ["Sul Catarinense"])]
    vig, prox, nmax, ign = classificar_avisos(avs, ["Sul Catarinense"], AGORA)
    assert vig == [] and nmax == 0 and len(prox) == 1


def test_regiao_fora_e_ignorada():
    avs = [_av("Perigo", "2026-12-07 00:00:00.0", "2026-12-07 23:59:00.0", ["Oeste Catarinense"])]
    assert classificar_avisos(avs, ["Sul Catarinense"], AGORA)[:3] == ([], [], 0)


def test_data_ilegivel_conta_como_falha():
    avs = [_av("Perigo", "lixo", "2026-12-07 23:59:00.0", ["Sul Catarinense"])]
    assert classificar_avisos(avs, ["Sul Catarinense"], AGORA)[3] == 1


def test_aviso_expirado_nao_e_vigente():
    avs = [_av("Perigo", "2026-12-05 00:00:00.0", "2026-12-06 23:59:00.0", ["Sul Catarinense"])]
    vig, prox, nmax, ign = classificar_avisos(avs, ["Sul Catarinense"], AGORA)
    assert vig == [] and prox == [] and nmax == 0
