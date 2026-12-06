from src.relatorios import llm_local


def test_servidor_local_disponivel_retorna_false_quando_offline(monkeypatch):
    def _raise(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(llm_local.urllib.request, "urlopen", _raise)
    assert llm_local.servidor_local_disponivel(timeout=0.1) is False


def test_sintetizar_situacao_bacia_extrai_conteudo_openai(monkeypatch):
    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"choices":[{"message":{"content":"Cota estavel em 79 cm, sem chuva."}}]}'

    monkeypatch.setattr(llm_local.urllib.request, "urlopen", lambda *a, **k: _FakeResp())
    out = llm_local.sintetizar_situacao_bacia("Cota ERAB 79 cm")
    assert out == "Cota estavel em 79 cm, sem chuva."
