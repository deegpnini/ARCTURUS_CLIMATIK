import pandas as pd
from src.coleta import coletar_montante_soap as cms


def test_datum_relativo_e_faixa_fisica_montante_soap():
    assert cms.calcular_cota_relativa_cm("84536000", 10859.63) == 2.63
    assert cms.calcular_cota_relativa_cm("84538500", 9518.13) == 0.13

    serie = pd.Series([-10.0, 0.0, 10857.0, 11186.5, 25000.0])
    filtrada = cms.filtrar_faixa_fisica_cm(serie)
    assert filtrada.isna().tolist() == [True, True, False, False, True]
