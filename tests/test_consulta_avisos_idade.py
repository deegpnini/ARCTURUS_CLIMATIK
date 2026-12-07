import json
from datetime import datetime
import src.relatorios.consulta_mesorregiao as cm

AGORA = datetime(2026, 12, 7, 17, 21)


def _av(sev, ini, fim):
    return {"evento": "Tempestade", "severidade": sev, "inicio": ini, "fim": fim,
            "regioes": [{"uf": "SC", "mesorregiao": "Sul Catarinense"}]}


def test_arquivo_velho_vira_desatualizado(tmp_path, monkeypatch):
    p = tmp_path / "avisos_ativos.json"
    p.write_text(json.dumps({"timestamp_coleta": "2026-12-07 10:00:00", "avisos": []}), encoding="utf-8")
    monkeypatch.setattr(cm, "AVISOS_PATH", p)
    assert cm.avisos_estruturados("São Ludgero", agora=AGORA)["status"] == "desatualizado"


def test_aviso_futuro_nao_e_vigente(tmp_path, monkeypatch):
    p = tmp_path / "avisos_ativos.json"
    avs = [_av("Perigo", "2026-12-09 00:00:00.0", "2026-12-09 23:59:00.0")]
    p.write_text(json.dumps({"timestamp_coleta": "2026-12-07 17:14:54", "avisos": avs}), encoding="utf-8")
    monkeypatch.setattr(cm, "AVISOS_PATH", p)
    r = cm.avisos_estruturados("São Ludgero", agora=AGORA)
    assert r["status"] == "ok" and r["vigentes"] == [] and len(r["proximos"]) == 1
