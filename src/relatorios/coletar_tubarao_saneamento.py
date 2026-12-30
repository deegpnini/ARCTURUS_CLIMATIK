import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.relatorios.monitor_continuo import salvar_no_historico
from playwright.sync_api import sync_playwright
import json
from datetime import datetime


def coletar_cota():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()

        print("Abrindo Tubarão Saneamento...")
        try:
            page.goto("https://tubaraosaneamento.com.br/nivelriotubarao_termometro/get_historico", timeout=60000)
            page.wait_for_timeout(5000)
        except Exception as e:
            print(f"⚠️ Erro ao carregar a página: {e}")
            browser.close()
            return

        info = page.evaluate("""() => {
            const bodyTxt = document.body.innerText || "";
            const m = bodyTxt.match(/Última atualização em\\s*(\\d{2}:\\d{2})/i);
            const charts = (window.Chart && Chart.instances) ? Object.values(Chart.instances) : [];
            const series = charts.map(c => ({
                labels: c.data?.labels || [],
                values: c.data?.datasets?.[0]?.data || []
            }));
            const domVals = Array.from(document.querySelectorAll('.chartjs-value')).map(e => e.innerText.trim());
            return { ultima_atualizacao: m ? m[1] : null, series, domVals };
        }""")

        cota_metros = None
        hora_oficial = info.get("ultima_atualizacao")
        serie_pontos = []

        if info.get("series") and info["series"][0].get("values"):
            for item in info["series"][0]["values"]:
                try:
                    y = float(item["y"] if isinstance(item, dict) else item)
                    x = item.get("x") if isinstance(item, dict) else None
                    if 0.1 <= y <= 6.0:
                        serie_pontos.append({"hora": x, "cota_m": y})
                except (TypeError, ValueError):
                    continue
            if serie_pontos:
                cota_metros = serie_pontos[-1]["cota_m"]
                hora_oficial = serie_pontos[-1]["hora"] or hora_oficial

        if cota_metros is None and info.get("domVals"):
            valores = []
            for texto in info["domVals"]:
                try:
                    v = float(texto.replace(",", "."))
                    if 0.1 <= v <= 6.0:
                        valores.append(v)
                except (ValueError, TypeError):
                    continue
            if valores:
                cota_metros = valores[-1]

        if cota_metros is not None:
            resultado = {
                "fonte": "Tubarão Saneamento (ERAB)",
                "cota_metros": cota_metros,
                "cota_cm": cota_metros * 100,
                "hora_oficial_erab": hora_oficial,
                "serie_horaria": serie_pontos,
                "data_extracao": datetime.now().isoformat(),
                "qc": "VALIDO",
            }
            qc = salvar_no_historico(resultado)
            resultado["qc"] = qc

            with open("tubarao_saneamento_dados.json", "w", encoding="utf-8") as f:
                json.dump(resultado, f, indent=2, ensure_ascii=False)

            print(f"✅ Cota extraída: {cota_metros:.2f} m ({cota_metros*100:.0f} cm | ERAB {hora_oficial}; QC={qc})")
        else:
            print("⚠️ Nenhum valor numérico plausível encontrado na página.")
            resultado = {"fonte": "ERAB", "cota_metros": None, "cota_cm": None, "data_extracao": datetime.now().isoformat(), "qc": "CORROMPIDO"}
            salvar_no_historico(resultado)

        browser.close()


if __name__ == "__main__":
    coletar_cota()
