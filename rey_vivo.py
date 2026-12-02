"""
rey_vivo.py — "El rey del partido" completo desde el minuto 1 (2 dic 2026).

Antes la gráfica de quién manda cada 5 minutos se armaba solo en el navegador, con lo que pasaba mientras tenías la
página abierta: si entrabas al 60', los primeros 60 minutos salían vacíos. Ahora avisos.py (cada 5-10 min) llama a
corre(): pide a API-Football los partidos en vivo de las ligas importantes y, con las estadísticas de cada uno (tiros,
tiros a gol y de esquina), va sumando en cubetas de 5 minutos lo que cambió desde la vez anterior.

Firestore vivo/fut = {t, j: texto JSON {fid: {u: [valor local, valor visita, minuto], b: {cubeta: [local, visita]}, fin}}}
(en texto para que la página lo lea con un solo GET a la API REST de Firestore, sin cargar Firebase).
La página junta esto con los goles (que salen de los eventos de API-Football) y pinta las barras.
Consultas: 1 por corrida (partidos en vivo) + 1 por cada 20 partidos en vivo (estadísticas). La regla de Firestore
vivo/{doc} ya deja leer a cualquiera y solo escribe el robot.
"""
import json, time

# Ligas de API-Football que entran (las de Hoy que más se ven)
LIGAS = [262, 39, 140, 135, 78, 61, 2, 3, 848, 16, 13, 11, 143, 45, 48, 81, 137, 66, 94, 10, 9, 5, 22, 772, 536]
VAL = lambda S: (S.get("Total Shots") or 0) + (S.get("Shots on Goal") or 0) + (S.get("Corner Kicks") or 0)
NB = 18  # cubetas de 5 min (0-90; el agregado va a la última)


def _cub(m):
    return min(NB - 1, max(0, int(max(0, m - 1) // 5)))


def _num(v):
    try: return float(str(v).replace("%", "")) if v is not None else 0
    except Exception: return 0


def corre(av, af):
    now = int(time.time())
    try:
        doc = av.db.c.collection("vivo").document("fut").get()
        V = json.loads((doc.to_dict() or {}).get("j") or "{}") if doc.exists else {}
    except Exception as e:
        print("Rey del partido: no se pudo leer vivo/fut", repr(e)[:120]); V = {}
    vivos = af("fixtures", live="-".join(str(x) for x in LIGAS))
    ids = [str(f["fixture"]["id"]) for f in vivos if f.get("fixture", {}).get("id")]
    # los que estaban en vivo y ya no salen: se piden una última vez para cerrar sus números
    cerrar = [k for k, x in V.items() if not x.get("fin") and k not in ids]
    pide = (ids + cerrar)[:40]
    if not pide and not V: return
    F = []
    for i in range(0, len(pide), 20):
        F += af("fixtures", ids="-".join(pide[i:i + 20]))
    for f in F:
        fid = str(f["fixture"]["id"]); st = f["fixture"].get("status") or {}
        H = (f.get("teams") or {}).get("home", {}).get("id"); A = (f.get("teams") or {}).get("away", {}).get("id")
        S = {}
        for t in f.get("statistics") or []:
            S[t.get("team", {}).get("id")] = {s.get("type"): _num(s.get("value")) for s in t.get("statistics") or []}
        if H not in S or A not in S: continue
        vh, va = VAL(S[H]), VAL(S[A]); m = (st.get("elapsed") or 0) + (st.get("extra") or 0)
        x = V.setdefault(fid, {"b": {}})
        u = x.get("u")
        if u is None:
            # primera vez que lo vemos: lo que ya pasó se reparte parejo hasta el minuto actual
            n = _cub(m) + 1
            for c in range(n):
                b = x["b"].setdefault(str(c), [0, 0]); b[0] = round(b[0] + vh / n, 2); b[1] = round(b[1] + va / n, 2)
        elif m >= u[2]:
            dh, da = max(0, vh - u[0]), max(0, va - u[1])
            c0, c1 = _cub(u[2] + 1), _cub(m); n = c1 - c0 + 1
            for c in range(c0, c1 + 1):
                b = x["b"].setdefault(str(c), [0, 0]); b[0] = round(b[0] + dh / n, 2); b[1] = round(b[1] + da / n, 2)
        x["u"] = [vh, va, m]
        x["fin"] = st.get("short") in ("FT", "AET", "PEN", "AWD", "WO", "CANC", "ABD", "PST")
        if x["fin"] and not x.get("ft"): x["ft"] = now
    # se quedan 6 horas después de terminar
    V = {k: x for k, x in V.items() if not x.get("ft") or now - x["ft"] < 6 * 3600}
    av.db.c.collection("vivo").document("fut").set({"t": now, "j": json.dumps(V, separators=(",", ":"))})
    print(f"Rey del partido: {len(ids)} en vivo, {len(V)} guardados")
