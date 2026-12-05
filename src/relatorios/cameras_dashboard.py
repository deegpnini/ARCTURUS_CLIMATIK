import json
import re
from pathlib import Path
from dash import html
import dash_bootstrap_components as dbc

MAX_PLAYERS_SIMULTANEOS = 4

REGIOES_LABEL = {
    "BACIA_TUBARAO": ("🌊 Bacia do Tubarão", "info"),
    "SC": ("🗺️ SC", "primary"),
    "RS": ("🧉 RS", "warning"),
    "PR": ("🌲 PR", "success"),
    "SUL_SC": ("🏖️ Sul SC", "warning"),
    "SERRA_SC": ("⛰️ Serra SC", "success"),
    "LITORAL_SC": ("🌴 Litoral SC", "primary"),
    "VALE_ITAJAI_NORTE": ("🏞️ Vale / Norte SC", "secondary"),
    "OESTE_SC": ("🌾 Oeste SC", "dark"),
}


def carregar_cameras_ativas():
    p = Path("data/cameras_publicas.json")
    if not p.exists():
        return []
    try:
        dados = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(dados, dict):
            lista = dados.get("cameras", [])
        elif isinstance(dados, list):
            lista = dados
        else:
            return []
        ativas = [c for c in lista if isinstance(c, dict) and c.get("status") == "ATIVA"]
        return sorted(
            ativas,
            key=lambda x: (
                0 if x.get("regiao_arcturus") == "BACIA_TUBARAO" else 1,
                int(x.get("prioridade", 9)),
                0 if x.get("id") == "cam_000" else 1,
                str(x.get("id", "")),
            ),
        )
    except Exception:
        return []


def filtrar_cameras_por_aba(aba: str = "TODAS"):
    cams = carregar_cameras_ativas()
    chave = (aba or "TODAS").upper()
    if chave in ("TODAS", "ALL"):
        return cams
    if chave == "BACIA_TUBARAO":
        return [c for c in cams if c.get("regiao_arcturus") == "BACIA_TUBARAO"]
    if chave in ("SC", "RS", "PR"):
        return [
            c for c in cams
            if str(c.get("estado", "")).upper() == chave
            or (chave == "SC" and str(c.get("regiao_arcturus", "")).endswith("_SC"))
        ]
    return [c for c in cams if str(c.get("regiao_arcturus", "")).upper() == chave]


def extrair_video_id(url: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|embed/)([A-Za-z0-9_-]{11})", url or "")
    return m.group(1) if m else ""


def thumbnail_camera(cam: dict) -> str:
    if cam.get("thumbnail"):
        return str(cam["thumbnail"])
    vid = extrair_video_id(cam.get("url_youtube", ""))
    if vid:
        return f"https://img.youtube.com/vi/{vid}/hqdefault.jpg"
    return ""


def _is_web_oficial(cam: dict) -> bool:
    return cam.get("fonte") == "web_oficial" or bool(cam.get("url_web"))


def _player_embed(cam: dict, altura: str = "210px"):
    eh_web = _is_web_oficial(cam)
    vid = "" if eh_web else extrair_video_id(cam.get("url_youtube", ""))

    if eh_web:
        src = cam.get("url_embed") or cam.get("url_web") or ""
        borda = "1px solid #0dcaf0"
    elif vid:
        src = f"https://www.youtube.com/embed/{vid}?autoplay=1&mute=1&rel=0"
        borda = "1px solid #A855F7"
    else:
        return html.Div("Stream indisponível", className="text-muted small p-3")

    return html.Iframe(
        src=src,
        style={
            "width": "100%",
            "height": altura,
            "border": borda,
            "borderRadius": "6px",
            "backgroundColor": "#000",
        },
        allow="autoplay; fullscreen; encrypted-media; picture-in-picture",
    )


def renderizar_grade_cameras(aba_ativa: str = "TODAS", players_ativos: list[str] | None = None):
    ativos_set = list(dict.fromkeys(players_ativos or []))[-MAX_PLAYERS_SIMULTANEOS:]
    cams = filtrar_cameras_por_aba(aba_ativa)
    if not cams:
        return dbc.Alert(
            f"Nenhuma câmera ativa cadastrada ainda para '{aba_ativa}'.",
            color="secondary",
            className="small",
        )

    cards = []
    for c in cams:
        cid = str(c.get("id", ""))
        eh_web = _is_web_oficial(c)
        reg = c.get("regiao_arcturus", "BACIA_TUBARAO")
        reg_nome, reg_cor = REGIOES_LABEL.get(reg, (reg, "secondary"))
        estado = (c.get("estado") or "SC").upper()
        tipo = (c.get("tipo") or "visual").upper()
        url_externa = c.get("url_web") if eh_web else c.get("url_youtube", "#")
        rodando = cid in ativos_set
        thumb = thumbnail_camera(c)

        if rodando:
            visual_box = _player_embed(c, altura="210px")
        elif thumb:
            visual_box = html.Img(
                src=thumb,
                alt=f"{c.get('municipio', '')} - {c.get('canal', '')}",
                style={
                    "width": "100%",
                    "height": "210px",
                    "objectFit": "cover",
                    "borderRadius": "6px",
                    "backgroundColor": "#111827",
                },
            )
        else:
            visual_box = html.Div(
                f"📡 {c.get('canal', 'Fonte Oficial ERAB')} — Clique em Play para abrir",
                className="d-flex align-items-center justify-content-center text-info small fw-bold text-center px-2",
                style={
                    "width": "100%",
                    "height": "210px",
                    "borderRadius": "6px",
                    "backgroundColor": "#111827",
                    "border": "1px solid #0dcaf0",
                },
            )

        card = dbc.Col(
            dbc.Card(
                dbc.CardBody([
                    html.Div([
                        dbc.Badge(f"{estado} • {tipo}", color="dark", className="me-1 border border-secondary"),
                        dbc.Badge(reg_nome, color=reg_cor, className="me-1"),
                        dbc.Badge("● AO VIVO" if rodando else "PAUSADO", color="danger" if rodando else "secondary", className="float-end"),
                    ], className="mb-2"),
                    html.H6(f"{c.get('municipio', '')} — {c.get('canal', '')}", className="text-white fw-bold mb-2 text-truncate"),
                    html.Div(visual_box, className="mb-2"),
                    html.P(c.get("notas", ""), className="text-muted small mb-2", style={"minHeight": "34px"}),
                    dbc.ButtonGroup([
                        dbc.Button(
                            "⏹ Parar" if rodando else "▶ Play",
                            id={"type": "btn-toggle-player", "index": cid},
                            color="warning" if rodando else "info",
                            size="sm",
                            className="fw-bold",
                        ),
                        html.A(
                            "⛶ Tela Cheia",
                            href=url_externa or "#",
                            target="_blank",
                            rel="noopener noreferrer",
                            className="btn btn-sm btn-outline-info",
                        ),
                    ], className="w-100"),
                ]),
                className="bg-dark h-100 " + ("border-info shadow" if eh_web or rodando else "border-secondary"),
            ),
            xs=12, md=6, lg=4, className="mb-3",
        )
        cards.append(card)

    return dbc.Row(cards)


def buscar_camera_por_id(cam_id: str):
    if not cam_id:
        return None
    for c in carregar_cameras_ativas():
        if c.get("id") == cam_id:
            return c
    return None


def renderizar_player_selecionado(cam: dict | None = None):
    if not cam:
        cams = carregar_cameras_ativas()
        cam = cams[0] if cams else None
    if not cam:
        return html.Div()

    eh_web = _is_web_oficial(cam)
    vid = "" if eh_web else extrair_video_id(cam.get("url_youtube", ""))
    reg = cam.get("regiao_arcturus", "BACIA_TUBARAO")
    reg_nome, reg_cor = REGIOES_LABEL.get(reg, (reg, "info"))
    url_externa = cam.get("url_web") if eh_web else cam.get("url_youtube", "#")
    texto_botao = "⛶ Abrir portal oficial em tela cheia" if eh_web else "⛶ Abrir em tela cheia no YouTube"

    return dbc.Card(
        dbc.CardBody([
            dbc.Row([
                dbc.Col([
                    html.Div([
                        dbc.Badge("🎯 PLAYER SELECIONADO", color="danger", className="me-2"),
                        dbc.Badge(f"{cam.get('id', '').upper()} • P{cam.get('prioridade', 1)}", color="dark", className="me-1 border border-info"),
                        dbc.Badge(reg_nome, color=reg_cor),
                    ], className="mb-2"),
                    html.H5(f"📹 {cam.get('municipio', '')} — {cam.get('canal', '')}", className="text-info fw-bold mb-1"),
                    html.P(cam.get("titulo_stream", ""), className="text-white small mb-1"),
                    html.P(cam.get("notas", ""), className="text-muted small mb-2"),
                    html.A(
                        texto_botao,
                        href=url_externa or "#",
                        target="_blank",
                        rel="noopener noreferrer",
                        className="btn btn-sm btn-outline-info",
                    ),
                ], xs=12, lg=5, className="mb-3 mb-lg-0 d-flex flex-column justify-content-center"),
                dbc.Col([_player_embed(cam, altura="280px")], xs=12, lg=7),
            ]),
        ]),
        className="bg-dark border-info shadow mt-2 mb-3",
    )
