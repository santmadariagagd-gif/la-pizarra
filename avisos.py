"""
La Pizarra · Avisos al teléfono (29 oct 2026)

Corre cada 10 minutos en GitHub (.github/workflows/avisos.yml). Lee quién activó los avisos (avisos_tk/{uid}),
sus equipos favoritos (usuarios/{uid}.fav) y lo nuevo en Firebase, y manda notificaciones con Firebase Cloud Messaging:

  · Partidos de tus equipos (p.eq): "en un rato juega…" y el resultado final. Fútbol (API-Football), NFL y NBA (marcadores públicos de ESPN).
  · Goles (p.gol): cada gol de un partido de tus equipos de fútbol.
  · Amigos (p.soc): solicitudes de amistad, solicitudes aceptadas y comentarios en tus posts.
  · Retos (p.ret): cuando un amigo te reta a un duelo.
  · Los lunes en la mañana, tu resumen de la semana (también con p.cie).
  · Recordatorios de cierre (p.cie): la quiniela de Liga MX, el Survivor o el reto del día cierran pronto y no has jugado.
  · Sufrimiento ajeno (p.riv): cuando pierde el rival de toda la vida de tu equipo (América-Pumas, Real Madrid-Barça…).
Los textos cambian según cómo va el partido (remontadas, goles al final, goleadas, penales).

Si hay un partido de tus equipos en juego, se queda revisando ~9 minutos (cada minuto) para que los goles lleguen rápido.
Lo que ya se mandó se anota en sistema/avisos (solo GitHub lo lee) para no repetir.
Variables: FIREBASE_SA (llave de servicio, secreto), API_FOOTBALL_KEY (secreto). PRUEBA=1: no manda nada, solo imprime.
"""
import os, json, time, hashlib, urllib.request, urllib.parse
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

MX = ZoneInfo("America/Mexico_City")
PRUEBA = os.environ.get("PRUEBA") == "1"
AFK = os.environ.get("API_FOOTBALL_KEY", "").strip()
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
NFL_AB = {"WSH": "WAS", "LAR": "LA"}
NBA_AB = {"NY": "NYK", "SA": "SAS", "GS": "GSW", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"}
DU_T = {"mx": "Quiniela Liga MX", "fan": "Fantasy Champions", "rd": "Reto del día"}
AF_FIN, AF_NO = {"FT", "AET", "PEN"}, {"PST", "CANC", "ABD", "AWD", "WO", "TBD"}
DUR = 9 * 60          # cuánto se queda revisando si hay partido en juego
CADA = 60             # cada cuánto revisa en ese rato (1 llamada a API-Football por vuelta, solo con partido en juego)

def get_json(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "LaPizarra/1.0 (+https://lapizarra.mx)", "Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))

AF_N = 0
def af(ruta, **q):
    global AF_N
    if not AFK: return []
    AF_N += 1
    try:
        j = get_json("https://v3.football.api-sports.io/" + ruta + "?" + urllib.parse.urlencode(q), {"x-apisports-key": AFK})
    except Exception as e:
        print("API-Football:", ruta, e); return []
    if j.get("errors"): print("API-Football:", ruta, j.get("errors")); return []
    return j.get("response") or []

def hora(ts):
    return datetime.fromtimestamp(ts, MX).strftime("%-I:%M %p").replace("AM", "am").replace("PM", "pm")

def corta(s, n=70):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


# ---------- Textos con personalidad (29 oct 2026) ----------
# Cada aviso elige entre varias frases (siempre la misma para el mismo partido/persona, para no repetir al reintentar).
def elige(semilla, opciones):
    return opciones[int(hashlib.sha1(str(semilla).encode()).hexdigest(), 16) % len(opciones)]

# Nombres cortos en español (API-Football los trae en inglés o largos)
NOMBRES = {2287: "el América", 2286: "Pumas", 2278: "Chivas", 2283: "Atlas", 2295: "Cruz Azul", 2279: "Tigres", 2282: "Rayados",
           2281: "Toluca", 2292: "Pachuca", 2289: "León", 2291: "Puebla", 2285: "Santos", 2288: "Necaxa", 2280: "Xolos",
           541: "el Real Madrid", 529: "el Barça", 530: "el Atlético", 536: "el Sevilla", 543: "el Betis",
           33: "el Manchester United", 40: "el Liverpool", 50: "el Manchester City", 42: "el Arsenal", 47: "el Tottenham", 45: "el Everton", 49: "el Chelsea",
           505: "el Inter", 489: "el Milan", 496: "la Juventus", 497: "la Roma", 487: "la Lazio", 157: "el Bayern", 165: "el Dortmund", 85: "el PSG", 81: "el Marsella"}
def nombre(i, defecto):
    n = NOMBRES.get(i)
    return n[3:] if n and n.startswith("el ") else n[3:] if n and n.startswith("la ") else (n or defecto)
def nombre_art(i, defecto):   # "el América", "la Juventus"
    return NOMBRES.get(i) or defecto

# Rivales de toda la vida (en los dos sentidos). f = fútbol (id de API-Football), n = NFL, b = NBA
_PARES = [("f2287", "f2278"), ("f2287", "f2286"), ("f2287", "f2295"), ("f2278", "f2283"), ("f2279", "f2282"), ("f2286", "f2295"),
          ("f541", "f529"), ("f541", "f530"), ("f536", "f543"), ("f33", "f40"), ("f33", "f50"), ("f42", "f47"), ("f40", "f45"),
          ("f505", "f489"), ("f505", "f496"), ("f497", "f487"), ("f157", "f165"), ("f85", "f81"),
          ("nKC", "nLV"), ("nDAL", "nPHI"), ("nDAL", "nWAS"), ("nGB", "nCHI"), ("nPIT", "nBAL"), ("nNE", "nNYJ"), ("nSF", "nSEA"),
          ("bLAL", "bBOS"), ("bNYK", "bBOS"), ("bLAL", "bLAC"), ("bGSW", "bCLE")]
RIVALES = {}
for a, b in _PARES:
    RIVALES.setdefault(a, set()).add(b); RIVALES.setdefault(b, set()).add(a)

def titulo_gol(nuestro, nom, riv, yo, el, antes, peor, m, autogol, sem):
    """yo/el: marcador ya con el gol; antes: diferencia antes del gol; peor: la peor diferencia que tuvimos."""
    m = m or 0
    N = nom.upper()
    if nuestro:
        if yo - el == 0: return elige(sem, [f"⚽ ¡EMPATA {N}! Aquí hay partido", f"⚽ ¡Gol de {nom}! Se empareja todo", f"⚽ ¡{N} lo empata! No estaba muerto"])
        if yo > el and antes <= 0 and peor < 0: return elige(sem, [f"🔥 ¡LA REMONTADA! {nom} le da la vuelta", f"🔥 ¡{N} LO VOLTEÓ!", f"🔥 ¡De atrás para adelante! {nom} ya gana"])
        if yo > el and antes == 0 and m >= 80: return elige(sem, [f"⚽ ¡GOL DE {N} AL {m}'! Que alguien detenga el reloj", f"⚽ ¡{N} lo gana al final! ¡Gol al {m}'!", f"⚽ ¡En el último suspiro! Gol de {nom}"])
        if yo - el >= 3: return elige(sem, [f"⚽ ¡Otro de {nom}! Esto ya es goleada", f"⚽ ¡Y van {yo}! {nom} no tiene piedad", f"⚽ ¡Baile! Gol de {nom}"])
        if m and m <= 5: return elige(sem, [f"⚽ ¡Tempranero! Gol de {nom} al {m}'", f"⚽ ¡Ni se habían acomodado! Gol de {nom}"])
        return elige(sem, [f"⚽ ¡GOOOL DE {N}!", f"⚽ ¡Gol de {nom}! Grítalo", f"⚽ ¡GOL! {nom} pega primero" if yo == 1 and el == 0 else f"⚽ ¡GOL DE {N}!", f"⚽ ¡Gooool! Anota {nom}"])
    if autogol: return elige(sem, [f"🤦 Autogol de {nom}…", f"🤦 Nos la metimos solos: autogol de {nom}"])
    if yo - el == 0 and m >= 80: return elige(sem, [f"💔 {riv} lo empata al {m}'…", f"💔 Se nos escapó al final: empata {riv}"])
    if yo < el and antes > 0: return elige(sem, [f"😱 {riv} le da la vuelta a {nom}", f"😱 Se voltea el partido: gana {riv}"])
    if el - yo >= 3: return elige(sem, [f"🙈 Otro de {riv}. Mejor ni veas", f"🙈 {riv} ya va {el}-{yo}. Paciencia…"])
    if m >= 85 and yo < el: return elige(sem, [f"💔 Gol de {riv} al {m}'. Duele", f"💔 {riv} anota al final. Ni modo"])
    return elige(sem, [f"😬 Gol de {riv}", f"😬 Nos anotó {riv}. Respira", f"😬 Gol de {riv}. Todavía hay tiempo" if (m or 0) < 75 else f"😬 Gol de {riv}"])

def titulo_final(nom, riv, yo, el, peor, mejor, py, pe, sem):
    if py is not None and pe is not None and yo == el:
        return f"😮‍💨 ¡{nom} gana en penales!" if py > pe else f"💔 Se fue en penales: {nom} cae {py}-{pe}"
    if yo > el:
        if yo - el >= 3: return elige(sem, [f"🔥 ¡Goleada de {nom}!", f"🔥 ¡{nom} dio cátedra! Ganó {yo}-{el}", f"🔥 ¡Bailó {nom}! Ganó {yo}-{el}"])
        if peor < 0: return elige(sem, [f"🔥 ¡{nom} lo remontó y ganó!", f"🔥 ¡Remontada completa! Ganó {nom}"])
        if yo - el == 1: return elige(sem, [f"😮‍💨 ¡Sufrido, pero ganó {nom}!", f"✅ Ganó {nom}. Con el corazón en la mano", f"✅ ¡Tres puntos para {nom}!"])
        return elige(sem, [f"✅ ¡Ganó {nom}!", f"✅ {nom} cumplió y ganó", f"✅ ¡Victoria de {nom}!"])
    if yo < el:
        if el - yo >= 3: return elige(sem, [f"📈 Goleada en contra. Tu Sufrómetro va a subir", f"🙈 Mejor ni preguntes: {nom} perdió {yo}-{el}", f"💀 Noche para olvidar: {nom} perdió {yo}-{el}"])
        if mejor > 0: return elige(sem, [f"💔 {nom} lo tenía y lo dejó ir", f"💔 Iba ganando… y perdió {nom}"])
        return elige(sem, [f"❌ Perdió {nom}", f"❌ Hoy no se pudo: perdió {nom}", f"❌ Derrota de {nom}. Ya vendrán tiempos mejores"])
    if yo == 0: return elige(sem, [f"😴 {nom} empató 0-0. Ni modo", f"😴 Cero a cero. {nom} no pudo", f"🥱 Empate sin goles de {nom}"])
    if mejor > 0: return elige(sem, [f"😩 {nom} lo tenía y se lo empataron", f"😩 Se escapó la victoria: empató {nom}"])
    if peor < 0: return elige(sem, [f"😮‍💨 ¡{nom} rescató el empate!", f"👊 {nom} no se rindió y empató"])
    return elige(sem, [f"🤝 Empató {nom}", f"🤝 Reparten puntos: empató {nom}"])

def titulo_final_us(nom, gy, gr, pre, sem):
    paliza = 21 if pre == "n" else 20
    if gy > gr:
        if gy - gr >= paliza: return elige(sem, [f"🔥 ¡Paliza de los {nom}!", f"🔥 ¡Los {nom} pasaron por encima!"])
        if gy - gr <= 3: return elige(sem, [f"😮‍💨 ¡Sufrido! Ganaron los {nom}", f"😮‍💨 ¡De infarto! Ganaron los {nom}"])
        return elige(sem, [f"✅ ¡Ganaron los {nom}!", f"✅ Victoria de los {nom}"])
    if gy < gr:
        if gr - gy >= paliza: return elige(sem, [f"🙈 Mejor ni preguntes: perdieron los {nom}", f"💀 Noche para olvidar de los {nom}"])
        if gr - gy <= 3: return elige(sem, [f"💔 Por poquito… perdieron los {nom}", f"💔 Se les fue por nada: perdieron los {nom}"])
        return elige(sem, [f"❌ Perdieron los {nom}", f"❌ Hoy no se pudo: perdieron los {nom}"])
    return f"🤝 Empataron los {nom}"


class Avisos:
    def __init__(self, db, enviar):
        self.db, self.enviar_fcm = db, enviar
        self.now = time.time()
        self.E = db.lee_estado()
        self.E.setdefault("env", {}); self.E.setdefault("mk", {}); self.E.setdefault("conoc", {})
        self.subs = db.suscriptores()      # uid → {tk:[…], p:{…}}
        self.nuevos = 0

    # ---------- envío ----------
    def manda(self, uid, cat, titulo, cuerpo, url="/", clave=None):
        S = self.subs.get(uid)
        if not S or not S.get("tk"): return
        if cat and not S.get("p", {}).get(cat, 1): return
        if clave:
            if clave in self.E["env"]: return
            self.E["env"][clave] = int(self.now)
        self.nuevos += 1
        print(f"→ {uid[:6]}… [{cat}] {titulo} · {cuerpo}")
        if PRUEBA: return
        # para el tablero (25 nov 2026): cuántos avisos salen por día y por tipo (sin nombres)
        dia = time.strftime("%Y-%m-%d", time.localtime(self.now - 6 * 3600))
        C = self.E.setdefault("cnt", {}).setdefault(dia, {}); C[cat or "otro"] = C.get(cat or "otro", 0) + 1
        malos = self.enviar_fcm(S["tk"], {"t": titulo, "b": cuerpo, "u": url, "g": (clave or "")[:60]})
        if malos:
            S["tk"] = [t for t in S["tk"] if t not in malos]
            self.db.quita_tokens(uid, malos)

    def bienvenida(self):
        for uid, S in self.subs.items():
            for t in S.get("tk", []):
                h = hashlib.sha1(t.encode()).hexdigest()[:12]
                if h in self.E["conoc"]: continue
                self.E["conoc"][h] = int(self.now)
                print(f"→ {uid[:6]}… bienvenida")
                if not PRUEBA:
                    malos = self.enviar_fcm([t], {"t": "¡Listo! Avisos activados", "b": "Así te van a llegar los avisos de La Pizarra: goles de tus equipos, retos y lo que dicen tus amigos.", "u": "/?av=1", "g": "bienvenida"})
                    if malos: S["tk"] = [x for x in S["tk"] if x not in malos]; self.db.quita_tokens(uid, malos)

    # ---------- amigos y retos ----------
    def social(self):
        desde = self.E.get("soc_t") or (self.now - 15 * 60)
        hasta = self.now
        for a in self.db.nuevos("amistades", "t", desde):
            u, de, n = a.get("u") or [], a.get("de"), a.get("n") or {}
            otro = next((x for x in u if x != de), None)
            if not otro: continue
            if a.get("est") == "pend":
                N = n.get(de) or "Alguien"
                t, b = elige(a["_id"], [("👋 Nueva solicitud", f"{N} quiere ser tu amigo en La Pizarra"),
                                        ("👋 ¿Lo dejas entrar a tu banca?", f"{N} te mandó solicitud de amistad"),
                                        ("👋 Alguien te quiere en su grupo", f"{N} quiere ser tu amigo. Ya tendrás a quién retar")])
                self.manda(otro, "soc", t, b, "/?av=1", f"am-{a['_id']}")
            elif a.get("est") == "ok":
                N = n.get(otro) or "Tu amigo"
                t, b = elige(a["_id"], [("🤝 Ya son amigos", f"{N} aceptó tu solicitud. Ya pueden retarse"),
                                        ("🤝 Solicitud aceptada", f"{N} ya está en tu banca. Que empiece la rivalidad")])
                self.manda(de, "soc", t, b, "/#amigos", f"amok-{a['_id']}")
        for d in self.db.nuevos("duelos", "t", desde):
            if d.get("est") != "pend": continue
            de, n = d.get("de"), d.get("n") or {}
            otro = next((x for x in d.get("u") or [] if x != de), None)
            if otro:
                N, T, e = n.get(de) or "Un amigo", DU_T.get(d.get("tipo"), "duelo"), d.get("e") or ""
                t, b = elige(d["_id"], [(f"⚔️ {N} te retó", f"{T}{' · ' + e if e else ''}. ¿Aceptas o le sacas?"),
                                        (f"⚔️ {N} te está buscando", f"Te retó a un duelo de {T}{' · ' + e if e else ''}. No te rajes"),
                                        (f"⚔️ Te tiraron el guante", f"{N} te retó: {T}{' · ' + e if e else ''}")])
                self.manda(otro, "ret", t, b, "/?av=1", f"du-{d['_id']}")
        # comentarios: posts de las últimas 2 semanas cuyo contador de comentarios subió
        nc = self.E.setdefault("nc", {})
        vivos = set()
        for p in self.db.nuevos("posts", "t", self.now - 14 * 86400):
            pid, c = p["_id"], int(p.get("nc") or 0); vivos.add(pid)
            antes = nc.get(pid)
            nc[pid] = c
            if antes is None or c <= antes or p.get("uid") not in self.subs: continue
            for cm in self.db.comentarios(pid, min(5, c - antes)):
                if cm.get("uid") == p.get("uid"): continue
                N = cm.get("n") or "Un amigo"
                t = elige(cm["_id"], [f"💬 {N} comentó tu post", f"💬 {N} te contestó", f"💬 {N} tiene algo que decir"])
                self.manda(p["uid"], "soc", t, f"“{corta(cm.get('tx'), 90)}”", "/#amigos", f"co-{pid}-{cm['_id']}")
        for k in list(nc):
            if k not in vivos: del nc[k]
        self.E["soc_t"] = hasta

    # ---------- recordatorios de cierre (29 oct 2026) ----------
    # Si algo cierra en la próxima hora y media y no has hecho tus picks, te avisa una vez. Solo a quien ya juega:
    # quiniela Liga MX (hizo picks la jornada anterior), Survivor (sigue vivo) y reto del día (contestó ayer: cuida su racha).
    # ---------- resumen de la semana (3 nov 2026) ----------
    # Los lunes entre 9 am y 12 pm (CDMX), un aviso con lo tuyo de la semana; al tocarlo se abre "Tu semana en La Pizarra".
    def lineas_semana(self, uids=None):
        """{uid: [renglones]} con cómo le fue a cada quien la semana pasada (lo usan el aviso y el correo del lunes)."""
        sha = lambda u: hashlib.sha256(u.encode()).hexdigest()[:12]
        def lee(n):
            try: return json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "datos", n), encoding="utf-8"))
            except Exception: return {}
        Q, RT, SV, FU, FM = lee("qmx_tabla.json"), lee("rd_tabla.json"), lee("smx_tabla.json"), lee("fan_ucl.json"), lee("fan_mx.json")
        jq = sorted([int(j) for j, x in (Q.get("j") or {}).items() if x.get("fin")])
        tot = {h: sum((v or [0])[0] for v in (x.get("j") or {}).values()) for h, x in (Q.get("t") or {}).items()}
        rank = sorted(tot, key=lambda h: -tot[h])
        nj = lambda j: {18: "los cuartos", 19: "las semis", 20: "la final"}.get(j, f"la J{j}")
        def fan_ult(F):
            ks = [k for k, x in (F.get("j") or {}).items() if x.get("fin")]
            return max(ks, key=lambda k: F["j"][k].get("pr", 0)) if ks else None
        R = {}; self.est = {}   # est: lo mismo en tarjetas (ícono, qué, número grande, detalle) para el correo
        for uid in (uids if uids is not None else self.subs):
            h = sha(uid); P = []; T = self.est.setdefault(uid, [])
            q = (Q.get("t") or {}).get(h)
            if q and jq and str(jq[-1]) in (q.get("j") or {}):
                P.append(f"{q['j'][str(jq[-1])][0]} aciertos en {nj(jq[-1])}" + (f", vas {rank.index(h) + 1}º de {len(rank)}" if h in rank and len(rank) > 1 else ""))
                T.append(("🎯", "Quiniela Liga MX", f"{q['j'][str(jq[-1])][0]} aciertos", f"en {nj(jq[-1])}" + (f" · vas {rank.index(h) + 1}º de {len(rank)}" if h in rank and len(rank) > 1 else "")))
            r = (RT.get("t") or {}).get(h)
            if r and (r.get("w") or [0, 0])[1]:
                P.append(f"reto del día: {r['w'][0]} de {r['w'][1]}" + (f" (racha de {r['r']})" if r.get("r", 0) >= 2 else ""))
                T.append(("🧠", "Reto del día", f"{r['w'][0]} de {r['w'][1]}", f"racha de {r['r']} 🔥" if r.get("r", 0) >= 2 else "respuestas buenas"))
            sv = (SV.get("t") or {}).get(h)
            if sv:
                P.append("sigues vivo en el Survivor" if sv.get("c") is None else f"caíste en el Survivor en la J{sv['c']}")
                T.append(("🛡️", "Survivor Liga MX", "Vivo" if sv.get("c") is None else "Fuera", "sigues en pie" if sv.get("c") is None else f"caíste en la J{sv['c']}"))
            for F, nom in ((FM, "Fantasy Liga MX"), (FU, "Fantasy Champions")):
                k = fan_ult(F); x = (F.get("tabla") or {}).get(h)
                if k and x and k in (x.get("j") or {}):
                    P.append(f"{nom}: {x['j'][k]} pts"); T.append(("⚽", nom, f"{x['j'][k]} pts", "última jornada"))
            R[uid] = P
        return R

    def lo_que_viene(self):
        """Renglones de lo que cierra en los próximos 8 días (para el correo del lunes)."""
        from correos import cuando, NJ
        L = []; self.prox = []   # prox: (cuándo, qué) para el correo
        for jd in sorted(self.db.rango("qmx_jornadas", "primero", self.now, self.now + 8 * 86400), key=lambda x: x["_ts"]):
            j = jd.get("j"); n = NJ.get(j, f"la jornada {j}")
            L.append(f"Quiniela Liga MX: {n} cierra {cuando(jd['_ts'])}")
            self.prox.append((jd["_ts"], f"Quiniela Liga MX: cierra {n}"))
        L.append("Un reto nuevo cada día en la portada")
        return L

    def semanal(self):
        ahora = datetime.now(MX)
        if ahora.weekday() != 0 or not (9 <= ahora.hour < 12): return
        sem = ahora.date().isoformat()
        for uid, P in self.lineas_semana().items():
            b = " · ".join(P[:3]) if P else "Mira cómo les fue a tus equipos y lo que viene esta semana."
            self.manda(uid, "cie", "📊 Tu semana en La Pizarra", b[:1].upper() + b[1:], "/?sem=1", f"sem-{sem}-{uid[:8]}")

    # ---------- respaldo del periódico (3 nov 2026) ----------
    # GitHub a veces se salta la corrida programada del martes. De martes a jueves, si alguna liga no tiene publicado el
    # periódico de la última semana terminada (D.week de la página), se dispara "Periódico de las ligas" (máx. cada 3 h).
    def periodico(self):
        ahora = datetime.now(MX)
        if ahora.weekday() not in (1, 2, 3) or (ahora.weekday() == 1 and ahora.hour < 10) or ahora.hour < 7: return   # el martes, el normal sale 8:30
        tok, repo = os.environ.get("GH_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "")
        if not tok or not repo: return
        if time.time() - self.E.get("per_t", 0) < 3 * 3600: return
        aqui = os.path.dirname(os.path.abspath(__file__))
        try:
            import re as _re
            t = open(os.path.join(aqui, "docs", "index.html"), encoding="utf-8").read()
            m = _re.search(r'"week":\s*(\d+)', t); w = int(m.group(1)) if m else 0
            ligas = [str(x.get("liga")) for x in json.load(open(os.path.join(aqui, "periodico.json"), encoding="utf-8")).get("ligas") or [] if x.get("liga")]
        except Exception as e:
            print("Periódico: no se pudo revisar", e); return
        falta = []
        for lg in ligas:
            try: u = json.load(open(os.path.join(aqui, "docs", "periodico", lg, "ultimo.json"), encoding="utf-8")).get("w", 0)
            except Exception: u = 0
            if w and u < w: falta.append(lg)
        if not falta: return
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/periodico.yml/dispatches", data=json.dumps({"ref": "main"}).encode(),
                                     headers={"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}, method="POST")
        try: urllib.request.urlopen(req, timeout=20); print(f"Periódico: faltaba la semana {w} en {falta}; se disparó la corrida")
        except Exception as e: print("Periódico: no se pudo disparar", e)
        self.E["per_t"] = int(time.time())

    def cierres(self):
        lo, hi = self.now, self.now + 90 * 60
        sha = lambda u: hashlib.sha256(u.encode()).hexdigest()[:12]
        lee = lambda n: json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "datos", n), encoding="utf-8"))
        def falta(ts):
            m = max(5, int(round((ts - self.now) / 300.0)) * 5)
            return f"{m} min" if m < 60 else "una hora" if m <= 65 else f"{m // 60} h {m % 60} min"
        for jd in self.db.rango("qmx_jornadas", "primero", lo, hi):
            jid, sl, j, ts = jd["_id"], jd.get("s"), jd.get("j"), jd["_ts"]
            if j == "llave": nj, prev = "la Llave de la Liguilla", f"{sl}-17"   # a quien jugó la 17 y no ha llenado su llave
            elif not isinstance(j, int): continue
            else:
                nj = {18: "los cuartos de final", 19: "las semifinales", 20: "la final"}.get(j, f"la jornada {j}")   # 18-20 = Liguilla
                prev = f"{sl}-{j - 1}"
            Q = self.db.donde("qmx_picks", "jid", "in", [jid, prev])
            jug = {d.get("uid") for d in Q if d.get("jid") == prev}
            hechos = {d.get("uid") for d in Q if d.get("jid") == jid and (d.get("p") or {})}
            if j == 1 and sl and sl[1:].isdigit():   # 2 dic 2026: jornada 1 de un torneo nuevo → a quien jugó el torneo anterior
                ant = f"A{int(sl[1:]) - 1}" if sl[0] == "C" else f"C{sl[1:]}"
                jug = {d.get("uid") for d in self.db.donde("qmx_picks", "s", "==", ant)}
            for uid in (jug - hechos) & set(self.subs):
                t = elige(f"{jid}{uid}", [f"⏰ {nj.capitalize()} cierra en {falta(ts)}", f"⏰ ¡Ojo! Quedan {falta(ts)} para tus picks", f"⏰ Se te va {nj}"])
                self.manda(uid, "cie", t, "Todavía no haces tus picks de la Quiniela Liga MX.", "/#quinielamx", f"cie-q-{jid}-{uid[:8]}")
            if j == "llave" or j > 17 or j == 1: continue   # el Survivor no sigue en la Liguilla; en la 1 nadie ha jugado todavía
            S = self.db.donde("smx_picks", "jid", "in", [jid, prev])
            try: TS = lee("smx_tabla.json"); TS = TS.get("t") if TS.get("s") == sl else {}
            except Exception: TS = {}
            jug = {d.get("uid") for d in S if d.get("jid") == prev}
            hechos = {d.get("uid") for d in S if d.get("jid") == jid}
            for uid in (jug - hechos) & set(self.subs):
                if (TS.get(sha(uid)) or {}).get("c") is not None: continue   # ya está fuera
                self.manda(uid, "cie", "🛡️ Te puedes quedar fuera del Survivor", f"La jornada {j} cierra en {falta(ts)} y no has escogido equipo. Si no escoges, quedas eliminado.", "/#quinielamx", f"cie-s-{jid}-{uid[:8]}")
        for rd in self.db.rango("retos_dia", "cierre", lo, hi):
            f, ts = rd["_id"], rd["_ts"]
            ayer = (datetime.fromisoformat(f) - timedelta(days=1)).date().isoformat()
            R = self.db.donde("rd_resp", "f", "in", [ayer, f])
            jug = {d.get("uid") for d in R if d.get("f") == ayer}
            hechos = {d.get("uid") for d in R if d.get("f") == f}
            try: RT = lee("rd_tabla.json").get("t") or {}
            except Exception: RT = {}
            try:
                x = (lee("reto_dia.json").get("d") or {}).get(f) or {}
                q = f"Hoy: {x.get('hn') or x.get('h')} vs {x.get('an') or x.get('a')}. Contesta antes de que empiece." if (x.get("hn") or x.get("h")) else ""
            except Exception: q = ""
            for uid in (jug - hechos) & set(self.subs):
                r = int((RT.get(sha(uid)) or {}).get("r") or 0)   # racha de aciertos según la última tabla
                t = f"🔥 Cuida tu racha de {r}: el reto cierra en {falta(ts)}" if r >= 2 else f"⏰ El reto del día cierra en {falta(ts)}"
                self.manda(uid, "cie", t, corta(q, 110) or "Contesta antes de que empiece el partido.", "/#hoy", f"cie-rd-{f}-{uid[:8]}")

    # ---------- que regrese la gente (30 nov 2026) ----------
    def jd_racha(self):
        """El jugador del día: de 7 a 9 pm, a quien trae racha (ganó ayer) y hoy no ha terminado, una vez por día."""
        mx = datetime.fromtimestamp(self.now, ZoneInfo("America/Mexico_City"))
        if not (19 <= mx.hour < 21): return
        hoy, ayer = mx.date().isoformat(), (mx.date() - timedelta(days=1)).isoformat()
        for uid in list(self.subs):
            if f"jdr-{hoy}-{uid[:8]}" in self.E["env"]: continue
            try: d = (json.loads(self.db.usuario(uid).get("jd") or "{}").get("d")) or {}
            except Exception: continue
            if (d.get(hoy) or {}).get("w") is not None or (d.get(ayer) or {}).get("w") != 1: continue
            r, f = 0, mx.date() - timedelta(days=1)
            while (d.get(f.isoformat()) or {}).get("w") == 1: r += 1; f -= timedelta(days=1)
            t = f"🔥 Racha de {r}: falta el jugador del día" if r >= 2 else "🔎 ¿Le atinas otra vez? El jugador del día te espera"
            b = "Tienes hasta la medianoche para adivinarlo." if not (d.get(hoy) or {}).get("g") else f"Llevas {len(d[hoy]['g'])} de 6 intentos; tienes hasta la medianoche."
            self.manda(uid, "jd", t, b, "/?jugador=mx", f"jdr-{hoy}-{uid[:8]}")

    def jd_amigos(self):
        """3 dic 2026, carrilla: de 9 a 10:30 pm, a quien ya terminó un jugador del día, cómo le fue contra sus amigos que también lo jugaron.
        Si un amigo lo sacó en menos intentos: "😏 Fulano lo adivinó en 2. Tú en 5". Si les ganó a todos: "🧠 Les ganaste a tus amigos".
        Una vez por día por persona. Categoría "jd". El log no imprime nombres."""
        mx = datetime.fromtimestamp(self.now, ZoneInfo("America/Mexico_City"))
        if not (mx.hour == 21 or (mx.hour == 22 and mx.minute < 30)): return
        hoy = mx.date().isoformat()
        pend = [u for u in self.subs if f"jda-{hoy}-{u[:8]}" not in self.E["env"]]
        if not pend: return
        amigos = {}
        for d in self.db.c.collection("amistades").stream():
            x = d.to_dict() or {}
            if x.get("est") != "ok": continue
            u = x.get("u") or []
            for a in u:
                for b in u:
                    if a != b: amigos.setdefault(a, set()).add(b)
        if not any(amigos.get(u) for u in pend): return
        cache = {}
        def res(uid):   # {dep: intentos (7 = no lo sacó)} de hoy, solo los terminados
            if uid not in cache:
                try: J = json.loads(self.db.usuario(uid).get("jd") or "{}")
                except Exception: J = {}
                deps = {"mx": J.get("d") or {}, **{k: v for k, v in (J.get("x") or {}).items() if isinstance(v, dict)}}
                cache[uid] = {k: (len(v[hoy].get("g") or []) if v[hoy].get("w") == 1 else 7) for k, v in deps.items()
                              if isinstance(v.get(hoy), dict) and v[hoy].get("w") is not None}
            return cache[uid]
        apodo = None
        NOMD = {"mx": "Liga MX", "eu": "Europa", "nfl": "NFL"}
        n = 0
        for uid in pend:
            yo = res(uid)
            if not yo or not amigos.get(uid): continue
            peor, gane = None, []
            for a in amigos[uid]:
                for dep, m in yo.items():
                    o = res(a).get(dep)
                    if o is None: continue
                    if o < m and (peor is None or m - o > peor[3]): peor = (a, dep, o, m - o)
                    elif o > m: gane.append((a, dep, o))
            if not peor and not gane: continue
            if apodo is None: apodo = {d.id: (d.to_dict() or {}).get("a") or "" for d in self.db.c.collection("perfiles").select(["a"]).stream()}
            if peor:
                a, dep, o, _ = peor; m = yo[dep]; nom = apodo.get(a) or "Un amigo"
                t = elige(f"{hoy}{uid}", [f"😏 {nom} lo sacó en {o}. Tú {'ni en 6' if m == 7 else f'en {m}'}",
                                          f"😏 {nom} te ganó en el jugador del día", f"😏 Ojo: {nom} lo adivinó en {o}"])
                b = f"El de {NOMD.get(dep, dep)}: {nom} en {o} {'intento' if o == 1 else 'intentos'}, tú {'no lo sacaste' if m == 7 else f'en {m}'}. Mañana hay revancha."
            else:
                a, dep, o = min(gane, key=lambda z: -z[2]); m = yo[dep]; nom = apodo.get(a) or "tu amigo"
                t = elige(f"{hoy}{uid}", ["🧠 Les ganaste a tus amigos en el jugador del día", "🧠 Hoy nadie de tus amigos pudo contigo", f"🧠 Le ganaste a {nom}"])
                b = f"El de {NOMD.get(dep, dep)}: tú en {m}, {nom} {'ni en 6' if o == 7 else f'en {o}'}. Presúmelo."
            self.manda(uid, "jd", t, b, "/?jugador=1", f"jda-{hoy}-{uid[:8]}"); n += 1
        if n: print(f"Jugador del día contra amigos: {n} avisos")

    def jd_diario(self):
        """1 dic 2026: de 10:30 am a 1 pm, "ya salieron los jugadores del día". A quien jugó alguno en los últimos 14 días, diario;
        a los demás solo lunes y jueves (para no cansar). Nunca a quien ya jugó hoy. Categoría "jd" (se apaga en la campanita)."""
        mx = datetime.fromtimestamp(self.now, ZoneInfo("America/Mexico_City"))
        if not ((mx.hour == 10 and mx.minute >= 30) or 11 <= mx.hour < 13): return
        hoy = mx.date().isoformat(); lim = (mx.date() - timedelta(days=14)).isoformat()
        for uid in list(self.subs):
            if f"jdd-{hoy}-{uid[:8]}" in self.E["env"]: continue
            try: J = json.loads(self.db.usuario(uid).get("jd") or "{}")
            except Exception: J = {}
            dias = [J.get("d") or {}] + list((J.get("x") or {}).values())
            if any((d.get(hoy) or {}).get("g") for d in dias): continue   # ya empezó alguno hoy
            reciente = any(f >= lim for d in dias for f, v in d.items() if (v or {}).get("w") is not None)
            if not reciente and mx.weekday() not in (0, 3): continue
            t = "🔎 Ya salieron los jugadores del día"
            b = "Liga MX, Europa y NFL: adivina a cada uno en 6 intentos." if reciente else "¿Adivinas al jugador de hoy? Liga MX, Europa y NFL, en 6 intentos."
            self.manda(uid, "jd", t, b, "/?jugador=1", f"jdd-{hoy}-{uid[:8]}")

    def qmx_ida(self):
        """2 dic 2026: cuando terminan todos los partidos de ida de una ronda de la Liguilla: cómo quedaron y a cuántos le atinaste.
        A quien tiene picks de esa ronda en la Quiniela Liga MX. Una vez por ronda (E["qmxida"]). Sin nombres de personas en el log."""
        try:
            import re as _re
            h = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "index.html"), encoding="utf-8").read()
            Q = json.loads(_re.search(r"^const D = (.*);$", h, _re.M).group(1)).get("qmx") or {}
        except Exception: return
        sl, J = Q.get("s"), Q.get("J") or {}
        for j in (18, 19, 20):
            X = J.get(str(j)) or J.get(j)
            if not X or not X.get("p"): continue
            P = X["p"]; ida, vta = P[:max(1, len(P) // 2)], P[max(1, len(P) // 2):]
            clave = f"{sl}-{j}"
            if clave in (self.E.get("qmxida") or []): continue
            ult = max(r[1] for r in ida)
            if self.now < ult + 105 * 60: continue                        # todavía se juega la ida
            if self.now > ult + 14 * 3600 or (vta and self.now > min(r[1] for r in vta)): # muy tarde: ya no se avisa
                self.E.setdefault("qmxida", []).append(clave); continue
            F = af("fixtures", ids="-".join(str(r[0]) for r in ida))
            if len(F) < len(ida) or any((f.get("fixture", {}).get("status") or {}).get("short") not in ("FT", "AET", "PEN") for f in F): continue
            corto = {"Guadalajara Chivas": "Chivas", "Club America": "América", "U.N.A.M. - Pumas": "Pumas", "Atletico San Luis": "San Luis", "Club Queretaro": "Querétaro"}
            nom = lambda t: corto.get(t.get("name", ""), t.get("name", ""))
            res = {}; txt = []
            for f in sorted(F, key=lambda f: f["fixture"]["timestamp"]):
                gl, gv = f["goals"]["home"], f["goals"]["away"]
                res[str(f["fixture"]["id"])] = "L" if gl > gv else "V" if gl < gv else "E"
                txt.append(f"{nom(f['teams']['home'])} {gl}-{gv} {nom(f['teams']['away'])}")
            ronda = {18: "los cuartos de final", 19: "las semifinales", 20: "la final"}[j]
            vuelta = ""
            if vta:
                d = datetime.fromtimestamp(min(r[1] for r in vta), MX)
                vuelta = " La vuelta es el " + ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"][d.weekday()] + "."
            n = 0
            for d in self.db.donde("qmx_picks", "jid", "==", f"{sl}-{j}"):
                uid, p = d.get("uid"), d.get("p") or {}
                if uid not in self.subs: continue
                tiene = [k for k in res if k in p]
                if not tiene: continue
                ok = sum(1 for k in tiene if p[k] == res[k])
                b = f"{', '.join(txt)}. Le atinaste a {ok} de {len(res)}.{vuelta}"
                self.manda(uid, "cie", f"📊 Así quedó la ida de {ronda}", b, "/#quinielamx", f"qida-{sl}-{j}-{uid[:8]}"); n += 1
            print(f"Liguilla: terminó la ida de {ronda}; avisos {n}")
            self.E.setdefault("qmxida", []).append(clave)

    def cfb_llave(self):
        """11 dic 2026: Llave del Playoff colegial. (1) Recordatorio a quien no la ha llenado: ~24 h y ~3 h antes del cierre.
        (2) Al terminar cada ronda, a quien la llenó: cuántos le atinó y sus puntos (1/2/4/8 por ronda)."""
        try: T = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "datos", "cfb_tabla.json"), encoding="utf-8"))
        except Exception: return
        L, s = T.get("L") or {}, T.get("s"); pr = L.get("pr"); seeds = L.get("seeds") or []
        if not pr or len(seeds) != 12: return
        jid = f"{s}-cfp"; E = self.E.setdefault("cfbll", {})
        falta = pr - self.now
        ventana = "24h" if 22 * 3600 <= falta <= 25 * 3600 else "3h" if 2 * 3600 <= falta <= 3.5 * 3600 else None
        docs = None
        if ventana and E.get("rec") != ventana:
            docs = docs or list(self.db.donde("cfb_picks", "jid", "==", jid))
            ya = {d.get("uid") for d in docs if (d.get("p") or {}).get("c")}
            cuando = "mañana a las 7 pm" if ventana == "24h" else "en unas horas"
            n = 0
            for uid in list(self.subs):
                if uid in ya: continue
                self.manda(uid, "cie", "🏈 Te falta tu Llave del Playoff", f"La Llave del Playoff colegial cierra {cuando}. Escoge quién gana cada partido, de la primera ronda al campeón.", "/?cfbll=1", f"cfbll-{ventana}-{uid[:8]}"); n += 1
            print(f"Llave del Playoff colegial, recordatorio {ventana}: {n}")
            E["rec"] = ventana
        R = L.get("r") or {}; PTS = {"r1": 1, "qf": 2, "sf": 4, "c": 8}; NOM = {"r1": "la primera ronda", "qf": "los cuartos", "sf": "las semifinales", "c": "la final"}
        hechas = E.setdefault("rondas", [])
        for ronda in ("r1", "qf", "sf", "c"):
            res = R.get(ronda); lista = res if isinstance(res, list) else [res]
            if ronda in hechas or not lista or any(x is None for x in lista): continue
            docs = docs or list(self.db.donde("cfb_picks", "jid", "==", jid))
            n = 0
            for d in docs:
                uid, p = d.get("uid"), d.get("p") or {}
                if uid not in self.subs or not p.get("c"): continue
                tot = 0; ac = 0
                for rr in ("r1", "qf", "sf", "c"):
                    rs = R.get(rr); rs = rs if isinstance(rs, list) else [rs]; mp = p.get(rr); mp = mp if isinstance(mp, list) else [mp]
                    for i, x in enumerate(rs):
                        if x is not None and i < len(mp) and mp[i] == x:
                            tot += PTS[rr]
                            if rr == ronda: ac += 1
                total_r = len(lista)
                if ronda == "c":
                    t = "🏆 ¡Le atinaste al campeón!" if ac else "🏆 Ya hay campeón nacional"
                else:
                    t = f"🏈 Tu Llave: {ac} de {total_r} en {NOM[ronda]}"
                self.manda(uid, "cie", t, f"Llevas {tot} puntos en tu Llave del Playoff colegial. Mira cómo vas en la tabla.", "/?cfbll=1", f"cfbllr-{ronda}-{uid[:8]}"); n += 1
            print(f"Llave del Playoff colegial, terminó {ronda}: avisos {n}")
            hechas.append(ronda)

    def qmx_arranca(self):
        """10 dic 2026: 20 a 5 minutos antes de cada partido de la Gran Final de la Liga MX, a todos los que tienen avisos (Recordatorios):
        arranca la final, vota ¿quién gana? y atínale al marcador. Una vez por partido."""
        try:
            import re as _re
            h = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "index.html"), encoding="utf-8").read()
            Q = json.loads(_re.search(r"^const D = (.*);$", h, _re.M).group(1)).get("qmx") or {}
        except Exception: return
        P = ((Q.get("J") or {}).get("20") or {}).get("p") or []
        hechos = self.E.setdefault("qmxarr", [])
        corto = {"Guadalajara Chivas": "Chivas", "Guadalajara": "Chivas", "Club America": "América", "U.N.A.M. - Pumas": "Pumas", "Atletico San Luis": "San Luis", "Club Queretaro": "Querétaro", "Tigres UANL": "Tigres"}
        for i, r in enumerate(sorted(P, key=lambda x: x[1])):
            fid, ko = r[0], r[1]
            if fid in hechos or not (300 <= ko - self.now <= 1200): continue
            noms = []
            for tid in (r[2], r[3]):
                try: T = (af("teams", id=tid) or [{}])[0].get("team") or {}
                except Exception: T = {}
                noms.append(corto.get(T.get("name", ""), T.get("name", "")) or "")
            vs = f"{noms[0]} vs {noms[1]}" if all(noms) else "La final"
            ida = "la ida de " if len(P) > 1 and i == 0 else "la vuelta de " if len(P) > 1 else ""
            n = 0
            for uid in list(self.subs):
                self.manda(uid, "cie", f"🏆 Arranca {ida}la Gran Final", f"{vs} en unos minutos. Vota quién gana y atínale al marcador en La Pizarra.", "/#hoy", f"qarr-{fid}-{uid[:8]}"); n += 1
            print(f"Gran Final: aviso de arranque a {n}")
            hechos.append(fid)

    def qmx_campeon(self):
        """2 dic 2026: cuando hay campeón de la Liga MX, a quien llenó la Llave: cuántos puntos sumó y si le atinó al campeón. Una vez por torneo."""
        try:
            import re as _re
            h = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "index.html"), encoding="utf-8").read()
            Q = json.loads(_re.search(r"^const D = (.*);$", h, _re.M).group(1)).get("qmx") or {}
        except Exception: return
        sl, L = Q.get("s"), Q.get("L") or {}; R = L.get("r") or {}; c = R.get("c")
        if c is None or sl in (self.E.get("qmxcamp") or []): return
        fin = [r[1] for r in ((Q.get("J") or {}).get("20") or {}).get("p") or []]
        if fin and self.now - max(fin) > 20 * 3600: self.E.setdefault("qmxcamp", []).append(sl); return   # viejo: no avisar tarde
        try: T = (af("teams", id=c) or [{}])[0].get("team") or {}
        except Exception: T = {}
        corto = {"Guadalajara Chivas": "Chivas", "Club America": "América", "U.N.A.M. - Pumas": "Pumas", "Atletico San Luis": "San Luis", "Club Queretaro": "Querétaro"}
        nom = corto.get(T.get("name", ""), T.get("name", "")) or "Ya hay"
        rq, rs = {int(x) for x in R.get("q") or []}, {int(x) for x in R.get("s") or []}
        n = 0
        for d in self.db.donde("qmx_picks", "jid", "==", f"{sl}-llave"):
            uid, p = d.get("uid"), d.get("p") or {}
            if uid not in self.subs or not isinstance(p, dict): continue
            q = [int(x) for x in p.get("q") or [] if x is not None]; s_ = [int(x) for x in p.get("s") or [] if x is not None]; mc = p.get("c")
            if not q: continue
            pts = sum(1 for t in q if t in rq) + 3 * sum(1 for t in s_ if t in rs) + (5 if mc is not None and int(mc) == int(c) else 0)
            b = ("¡Le atinaste al campeón! " if mc is not None and int(mc) == int(c) else "") + f"Tu Llave de la Liguilla sumó {pts} de 15 puntos. Presúmela."
            self.manda(uid, "cie", f"🏆 ¡{nom} campeón!" if T else "🏆 Ya hay campeón", b, "/?llave=1", f"qcamp-{sl}-{uid[:8]}"); n += 1
        print(f"Liguilla: hay campeón; avisos {n}")
        self.E.setdefault("qmxcamp", []).append(sl)

    def qmx_resultado(self):
        """Cuando termina una jornada de la Quiniela Liga MX: tus aciertos, tu lugar en la general y en tu grupo (sin nombres: el log es público)."""
        try: T = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "datos", "qmx_tabla.json"), encoding="utf-8"))
        except Exception: return
        fin = [int(j) for j, x in (T.get("j") or {}).items() if x.get("fin")]
        if not fin: return
        jf, sl = max(fin), T.get("s")
        clave_j = f"{sl}-{jf}"
        if self.E.get("qmxres") == clave_j: return
        try:
            al = datetime.fromisoformat(str(T.get("al")).replace("Z", "+00:00")).timestamp()
            if self.now - al > 36 * 3600: self.E["qmxres"] = clave_j; return   # viejo: no avisar tarde
        except Exception: pass
        tt = T.get("t") or {}
        tot = {h: sum((v[0] or 0) for v in (x.get("j") or {}).values()) for h, x in tt.items()}
        orden = sorted(tot, key=lambda h: -tot[h])
        lugar = lambda h, L: 1 + sum(1 for o in L if tot[o] > tot[h])
        sha = lambda u: hashlib.sha256(u.encode()).hexdigest()[:12]
        # grupos de la quiniela: miembros por grupo
        G = []
        try:
            for g in self.db.c.collection("grupos").stream():
                x = g.to_dict() or {}
                if "qmx" not in (x.get("modos") or []): continue
                G.append([m.id for m in g.reference.collection("miembros").stream()])
        except Exception as e: print("Quiniela: grupos", repr(e)[:100])
        nj = {18: "los cuartos de final", 19: "las semifinales", 20: "la final"}.get(jf, f"la jornada {jf}")
        for uid in list(self.subs):
            h = sha(uid); x = tt.get(h)
            if not x or str(jf) not in (x.get("j") or {}): continue
            ac = x["j"][str(jf)][0] or 0; pg = lugar(h, orden)
            txt = f"Hiciste {ac} {'acierto' if ac == 1 else 'aciertos'}. Vas {pg}º de {len(orden)} en la general"
            mios = max((g for g in G if uid in g), key=len, default=None)
            t = None
            if mios and len(mios) >= 2:
                hs = [sha(u) for u in mios if sha(u) in tot]
                if h in hs and len(hs) >= 2:
                    gl = lugar(h, hs); top = max(tot[o] for o in hs)
                    seg = sorted((tot[o] for o in hs if o != h), reverse=True)
                    txt += f" y {gl}º en tu grupo" + (f", a {top - tot[h]} del primero" if gl > 1 else f", le sacas {tot[h] - seg[0]} al segundo" if seg and tot[h] > seg[0] else ", empatado arriba")
                    # 3 dic 2026, carrilla: el último del grupo, el que manda y el que más se cayó esta jornada
                    antes = {o: tot[o] - (((tt.get(o) or {}).get("j") or {}).get(str(jf)) or [0])[0] for o in hs}
                    ga = 1 + sum(1 for o in hs if antes[o] > antes[h]); sem = f"{clave_j}{uid}"
                    solo = sum(1 for o in hs if tot[o] == tot[h]) == 1
                    if len(hs) >= 3 and gl == len(hs) and solo:
                        t = elige(sem, ["🥄 Eres la cuchara de palo de tu grupo", "🥄 Último lugar del grupo: alguien tenía que ser", "🥄 Vas hasta abajo en tu grupo. Hay que echarle ganas"])
                    elif gl - ga >= 2:
                        t = elige(sem, [f"📉 Te caíste {gl - ga} lugares en tu grupo", f"📉 Rodaste del {ga}º al {gl}º en tu grupo", "📉 Esta jornada te pasaron por encima"])
                    elif gl == 1 and ga > 1 and solo:
                        t = elige(sem, ["👑 Te subiste al primer lugar de tu grupo", "👑 Nuevo líder del grupo: tú", "👑 Arriba de todos en tu grupo. Que se note"])
                    elif gl == 1 and len(hs) >= 3 and solo:
                        t = elige(sem, ["👑 Sigues mandando en tu grupo", "👑 Nadie te alcanza en tu grupo"])
            t = t or elige(f"{clave_j}{uid}", [f"📊 Terminó {nj}", f"📊 Así quedaste en {nj}"])
            self.manda(uid, "cie", t, txt + ".", "/#quinielamx", f"qres-{clave_j}-{uid[:8]}")
        self.E["qmxres"] = clave_j

    # ---------- partidos ----------
    def favoritos(self):
        """F: {"f2286": {uid: "Pumas"}, "nKC": {...}} de quienes quieren avisos de partidos o goles.
        RV: {"f2287": {uid: "Pumas"}} rivales de toda la vida de sus equipos (para el sufrimiento ajeno)."""
        F, RV = {}, {}
        for uid, S in self.subs.items():
            p = S.get("p", {})
            for k, x in (self.db.favoritos(uid) or {}).items():
                if k[:1] not in "fnb": continue
                nom = (x or {}).get("n") or k[1:]
                if p.get("eq", 1) or p.get("gol", 1): F.setdefault(k, {})[uid] = nom
                if p.get("riv", 1):
                    for r in RIVALES.get(k, ()): RV.setdefault(r, {})[uid] = nom
        for r in list(RV):   # si también le va a ese equipo, no es su rival
            for uid in list(RV[r]):
                if uid in F.get(r, {}): del RV[r][uid]
        self.RV = RV
        return F

    def futbol(self, F, vivo_check):
        RV = getattr(self, "RV", {})
        ids = {int(k[1:]) for k in list(F) + list(RV) if k[0] == "f" and k[1:].isdigit()}
        if not ids or not AFK: return False
        hoy = datetime.now(MX).date().isoformat()
        dia = self.E.get("dia") or {}
        hid = hashlib.sha1(",".join(map(str, sorted(ids))).encode()).hexdigest()[:10]   # si cambian los favoritos, se vuelve a pedir
        if dia.get("f") != hoy or dia.get("ids") != hid or self.now - dia.get("t", 0) > 3 * 3600:
            L = af("fixtures", date=hoy, timezone="America/Mexico_City")
            if L or dia.get("f") != hoy:
                viejos = [x for x in dia.get("fx", []) if x["ts"] > self.now - 4 * 3600 and x.get("f") != hoy]
                fx = [{"id": x["fixture"]["id"], "ts": x["fixture"]["timestamp"], "h": x["teams"]["home"]["id"], "a": x["teams"]["away"]["id"],
                       "hn": x["teams"]["home"]["name"], "an": x["teams"]["away"]["name"], "lg": x["league"]["name"], "f": hoy} for x in L
                      if x["teams"]["home"]["id"] in ids or x["teams"]["away"]["id"] in ids]
                dia = {"f": hoy, "ids": hid, "t": int(self.now), "fx": viejos + fx}
                self.E["dia"] = dia
        mios = [x for x in dia.get("fx", []) if x["h"] in ids or x["a"] in ids]
        # empieza en un rato
        for x in mios:
            falta = x["ts"] - self.now
            if 0 < falta <= 35 * 60:
                for lado in ("h", "a"):
                    for uid, nom in F.get(f"f{x[lado]}", {}).items():
                        rid = x["a"] if lado == "h" else x["h"]
                        riv = nombre(rid, x["an"] if lado == "h" else x["hn"])
                        clasico = rid in {int(r[1:]) for r in RIVALES.get(f"f{x[lado]}", ())}
                        t = (elige(x["id"], [f"🔥 ¡Hoy es clásico! {nom} vs {riv}", f"🔥 Se juega el clásico: {nom} vs {riv}", f"🔥 Partido de rivalidad: {nom} vs {riv}"]) if clasico
                             else elige(f"{x['id']}{uid}", [f"⏰ En media hora juega {nom}", f"🍿 Prepara la botana: juega {nom}", f"⏰ Ya casi: {nom} sale a la cancha", f"📺 Prende la tele: juega {nom}"]))
                        self.manda(uid, "eq", t, f"{nom} {'vs' if lado == 'h' else 'en casa de'} {riv} · {hora(x['ts'])} · {x['lg']}", "/#favs", f"pre-f{x['id']}-{uid[:8]}")
        # en juego: marcador y final
        enj = [x for x in mios if x["ts"] - 10 * 60 < self.now < x["ts"] + 3.5 * 3600 and f"fin-f{x['id']}" not in self.E["env"]]
        if not enj or not vivo_check: return bool(enj)
        R = af("fixtures", ids="-".join(str(x["id"]) for x in enj[:20]))
        hay = False
        for r in R:
            fid, st = r["fixture"]["id"], r["fixture"]["status"]["short"]
            H, A, gh, ga = r["teams"]["home"], r["teams"]["away"], r["goals"]["home"], r["goals"]["away"]
            if st in AF_NO: self.E["env"][f"fin-f{fid}"] = int(self.now); continue
            if st == "NS": hay = True; continue
            gh, ga = int(gh or 0), int(ga or 0)
            visto = f"f{fid}" in self.E["mk"]
            mk = (self.E["mk"].get(f"f{fid}") or [0, 0, 0, 0]) + [0, 0]
            dmin, dmax = min(mk[2], gh - ga), max(mk[3], gh - ga)   # peor y mejor diferencia para el local en todo el partido
            m = r["fixture"]["status"].get("elapsed")
            if [gh, ga] != mk[:2] and (gh + ga) > mk[0] + mk[1]:
                goles = [e for e in r.get("events") or [] if e.get("type") == "Goal" and e.get("detail") != "Missed Penalty"]
                ult = goles[-1] if goles else None
                quien = (H if ult["team"]["id"] == H["id"] else A) if ult else (H if gh > mk[0] else A)
                autogol = bool(ult and ult.get("detail") == "Own Goal")
                autor = f" · {ult['player']['name']}" + (" (autogol)" if autogol else "") if ult and (ult.get("player") or {}).get("name") else ""
                mins = f" ({m}')" if m else ""
                for lado, T in (("h", H), ("a", A)):
                    for uid, nom in F.get(f"f{T['id']}", {}).items():
                        yo, el = (gh, ga) if lado == "h" else (ga, gh)
                        antes = (mk[0] - mk[1]) if lado == "h" else (mk[1] - mk[0])
                        peor = dmin if lado == "h" else -dmax
                        riv = nombre((A if lado == "h" else H)["id"], (A if lado == "h" else H)["name"])
                        t = titulo_gol(quien["id"] == T["id"], nom, riv, yo, el, antes, peor, m, autogol, f"{fid}{gh}{ga}")
                        hn, an = (nom, riv) if lado == "h" else (riv, nom)
                        self.manda(uid, "gol", t, f"{hn} {gh}-{ga} {an}{mins}{autor}", "/#favs", f"gol-f{fid}-{gh}-{ga}-{uid[:8]}")
            self.E["mk"][f"f{fid}"] = [gh, ga, dmin, dmax]
            if st in AF_FIN:
                if not visto: self.E["env"][f"fin-f{fid}"] = int(self.now); self.E["mk"].pop(f"f{fid}", None); continue   # no lo vimos en juego: no se avisa tarde
                pen = (r.get("score") or {}).get("penalty") or {}
                ph, pa = pen.get("home"), pen.get("away")
                for lado, T, O in (("h", H, A), ("a", A, H)):
                    yo, el = (gh, ga) if lado == "h" else (ga, gh)
                    py, pe = (ph, pa) if lado == "h" else (pa, ph)
                    peor, mejor = (dmin, dmax) if lado == "h" else (-dmax, -dmin)
                    riv = nombre(O["id"], O["name"])
                    for uid, nom in F.get(f"f{T['id']}", {}).items():
                        t = titulo_final(nom, riv, yo, el, peor, mejor, py, pe, f"{fid}{uid}")
                        hn, an = (nom, riv) if lado == "h" else (riv, nom)
                        self.manda(uid, "eq", t, f"{hn} {gh}-{ga} {an}" + (f" ({ph}-{pa} en penales)" if st == "PEN" and ph is not None else ""), "/#favs", f"fin-f{fid}-{uid[:8]}")
                    # sufrimiento ajeno: perdió el rival de toda la vida de tu equipo
                    if yo < el or (st == "PEN" and py is not None and pe is not None and py < pe):
                        for uid, mio in RV.get(f"f{T['id']}", {}).items():
                            if uid in F.get(f"f{O['id']}", {}): continue   # ya le llegó el final de su propio partido
                            yon = nombre_art(T["id"], T["name"])
                            t = elige(f"{fid}{uid}", [f"😏 Perdió {yon}", f"😏 Sufrimiento ajeno: perdió {yon}", f"😏 ¿Ya viste? Perdió {yon}", f"🍿 Perdió {yon}. Disfrútalo"])
                            b = elige(f"{fid}{uid}b", ["Hoy duermes tranquilo.", f"La afición de {mio} lo agradece.", "Mándale captura a tu amigo que le va.", "No es lo mismo que ganar, pero se le parece."])
                            self.manda(uid, "riv", t, f"{nombre(H['id'], H['name'])} {gh}-{ga} {nombre(A['id'], A['name'])}. {b}", "/#favs", f"riv-f{fid}-{uid[:8]}")
                self.E["env"][f"fin-f{fid}"] = int(self.now)
                self.E["mk"].pop(f"f{fid}", None)
            else:
                hay = True
        return hay

    def espn(self, F, liga, pre, ruta, mapa):
        RV = {k: v for k, v in getattr(self, "RV", {}).items() if k[0] == pre}
        keys = {k[1:] for k in list(F) + list(RV) if k[0] == pre}
        if not keys: return False
        # 27 nov 2026: ESPN contesta 403 a "LaPizarra/1.0 (+https://lapizarra.mx)" con Accept: application/json; ff_vivo.py entra bien así:
        try: j = get_json(f"{ESPN}/{ruta}/scoreboard", {"User-Agent": "La Pizarra (lapizarra.mx)", "Accept": "*/*"})
        except Exception as e: print("ESPN", liga, e); return False
        hay = False
        for ev in j.get("events") or []:
            C = (ev.get("competitions") or [{}])[0]; cs = C.get("competitors") or []
            st = (C.get("status") or ev.get("status") or {}).get("type", {}).get("state")
            ab = lambda c: mapa.get(c["team"]["abbreviation"], c["team"]["abbreviation"])
            ts = datetime.fromisoformat(ev["date"].replace("Z", "+00:00")).timestamp()
            if pre == "n" and st == "in":
                try: self.nfl_vivo(F, ev, C, cs, ab)
                except Exception as e: print("NFL en vivo:", repr(e)[:120])
            for c in cs:
                k = ab(c)
                if k not in keys: continue
                o = next((x for x in cs if x is not c), None)
                if not o: continue
                visto = f"{pre}{ev['id']}" in self.E.get("vis", {})
                gy, gr = int(float(c.get("score") or 0)), int(float(o.get("score") or 0))
                riv = o["team"].get("shortDisplayName") or o["team"].get("displayName") or ab(o)
                for uid, nom in F.get(pre + k, {}).items():
                    if st == "pre" and 0 < ts - self.now <= 35 * 60:
                        clasico = pre + ab(o) in RIVALES.get(pre + k, ())
                        t = (f"🔥 Partido de rivalidad: {nom} vs {riv}" if clasico else
                             elige(f"{ev['id']}{uid}", [f"⏰ En media hora juegan los {nom}", f"🍿 Prepara la botana: juegan los {nom}", f"📺 Prende la tele: juegan los {nom}"]))
                        self.manda(uid, "eq", t, f"{nom} {'vs' if c.get('homeAway') == 'home' else 'en casa de'} {riv} · {hora(ts)} · {liga}", "/#favs", f"pre-{pre}{ev['id']}-{uid[:8]}")
                    if st == "post" and visto:
                        self.manda(uid, "eq", titulo_final_us(nom, gy, gr, pre, f"{ev['id']}{uid}"), f"{nom} {gy}-{gr} {riv} · {liga}", "/#favs", f"fin-{pre}{ev['id']}-{uid[:8]}")
                if st == "post" and visto and gy < gr:   # sufrimiento ajeno
                    for uid, mio in RV.get(pre + k, {}).items():
                        if uid in F.get(pre + ab(o), {}): continue
                        yon = c["team"].get("shortDisplayName") or k
                        t = elige(f"{ev['id']}{uid}", [f"😏 Perdieron los {yon}", f"😏 Sufrimiento ajeno: perdieron los {yon}", f"🍿 ¿Ya viste? Perdieron los {yon}"])
                        self.manda(uid, "riv", t, f"{yon} {gy}-{gr} {riv} · {liga}. Hoy duermes tranquilo.", "/#favs", f"riv-{pre}{ev['id']}-{uid[:8]}")
                if st == "in" or (st == "pre" and 0 < ts - self.now <= 40 * 60): hay = True
                if st in ("pre", "in") and ts - self.now < 3600: self.E.setdefault("vis", {})[f"{pre}{ev['id']}"] = int(self.now)
        return hay

    # ---------- NFL (2 dic 2026) ----------
    def nfl_vivo(self, F, ev, C, cs, ab):
        """Anotaciones de tus equipos en vivo: tus TD, cuando te dan la vuelta, goles de campo que empatan o ponen arriba en el 4º
        y el aviso de "final de infarto" (4º cuarto, menos de 5 min, a 8 puntos o menos). Categoría "gol" (Goles y anotaciones)."""
        MK = self.E.setdefault("mkn", {}); eid = str(ev["id"])
        nuevo = {ab(c): int(float(c.get("score") or 0)) for c in cs}
        antes = MK.get(eid); MK[eid] = dict(nuevo, _t=int(self.now))
        stt = C.get("status") or {}; q = int(stt.get("period") or 0); reloj = stt.get("displayClock") or ""
        cuarto = {1: "1er cuarto", 2: "2º cuarto", 3: "3er cuarto", 4: "4º cuarto"}.get(q, "tiempo extra")
        try: seg = int(reloj.split(":")[0]) * 60 + int(reloj.split(":")[1])
        except Exception: seg = 900
        for c in cs:
            k = ab(c); o = next((x for x in cs if x is not c), None)
            if not o or not F.get("n" + k): continue
            ko = ab(o); gy, gr = nuevo[k], nuevo[ko]; riv = o["team"].get("shortDisplayName") or ko
            cuerpo = f"{{nom}} {gy}-{gr} {riv} · {cuarto} {reloj}".strip()
            if antes:
                dy, dr = gy - antes.get(k, gy), gr - antes.get(ko, gr); py, pr_ = antes.get(k, gy), antes.get(ko, gr)
                for uid, nom in F["n" + k].items():
                    sem = f"{eid}{gy}{gr}{uid}"; t = None
                    if dy >= 6:
                        if py <= pr_ and gy > gr and q >= 4 and seg <= 150: t = elige(sem, [f"🚨 ¡TD con {reloj} por jugar! Los {nom} se van arriba", f"🚨 ¡NO LO PUEDO CREER! TD de los {nom} y ganan {gy}-{gr}"])
                        elif py <= pr_ and gy > gr and q >= 4: t = elige(sem, [f"🔥 ¡TD y los {nom} se van arriba en el 4º!", f"🔥 ¡LO VOLTEARON! Touchdown de los {nom}", f"🔥 ¡Remontada en marcha! TD de los {nom}"])
                        elif py < pr_ and gy == gr: t = elige(sem, [f"🏈 ¡TD de los {nom} y se empata todo!", f"🏈 ¡Touchdown! Los {nom} lo empatan"])
                        elif gy - gr >= 17: t = elige(sem, [f"🏈 ¡Otro TD de los {nom}! Esto ya es paliza", f"🏈 ¡Y van {gy}! Los {nom} no tienen piedad"])
                        else: t = elige(sem, [f"🏈 ¡TOUCHDOWN de los {nom}!", f"🏈 ¡TD! Los {nom} llegan a la zona prometida", f"🏈 ¡Touchdown {nom}! Grítalo", f"🏈 ¡Seis puntos para los {nom}!"])
                    elif dy == 3 and q >= 4 and py <= pr_ and gy >= gr:
                        t = f"🎯 ¡Gol de campo y los {nom} {'empatan' if gy == gr else 'se van arriba'}!"
                    elif dr >= 6 and pr_ <= py and gr > gy:
                        t = elige(sem, [f"😱 TD de {riv} y les dan la vuelta a los {nom}", f"😱 Se voltea: {riv} anota y gana {gr}-{gy}"])
                    elif dr >= 6 and q >= 4 and gr > gy:
                        t = elige(sem, [f"😬 TD de {riv} en el 4º. Ahora pierden {gy}-{gr}", f"😬 Anota {riv}. Los {nom} abajo por {gr - gy}"])
                    if t: self.manda(uid, "gol", t, cuerpo.format(nom=nom), "/#favs", f"td-{eid}-{gy}-{gr}-{uid[:8]}")
            if q >= 4 and seg <= 300 and abs(gy - gr) <= 8 and f"inf-{eid}" not in self.E.setdefault("vis", {}):
                for uid, nom in F["n" + k].items():
                    t = (f"😰 Final de infarto: los {nom} ganan por {gy - gr}" if gy > gr else f"😰 Final de infarto: los {nom} pierden por {gr - gy}" if gy < gr else f"😰 ¡Empatados y quedan {reloj}! Los {nom}")
                    self.manda(uid, "gol", t, f"Quedan {reloj} · {cuerpo.format(nom=nom)}. Prende la tele.", "/#favs", f"inf-{eid}-{uid[:8]}")
        if q >= 4 and seg <= 300 and any(F.get("n" + ab(c)) for c in cs) and abs(list(nuevo.values())[0] - list(nuevo.values())[-1]) <= 8:
            self.E.setdefault("vis", {})[f"inf-{eid}"] = int(self.now)

    def _nfl_D(self):
        import re as _re
        h = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "index.html"), encoding="utf-8").read()
        return json.loads(_re.search(r"^const D = (.*);$", h, _re.M).group(1))

    def nfl_quiniela(self):
        """Recordatorio de la Quiniela NFL (2 dic 2026): a quien ha jugado esta temporada y no tiene picks de la semana. Dos momentos:
        4 h antes del primer partido de la semana (si no tiene ninguno) y 3 h antes de los del domingo (si le faltan los del domingo)."""
        D = self._nfl_D(); S = str(D.get("season")); G = D.get("sched") or []
        ts = lambda x: datetime.fromisoformat(x["ko"].replace("Z", "+00:00")).timestamp()
        fut = [x for x in G if x.get("ko") and x.get("hs") is None and ts(x) > self.now - 6 * 3600]
        if not fut: return
        w = min(x["w"] for x in fut); W = sorted([x for x in G if x["w"] == w and x.get("ko")], key=ts)
        pr = ts(W[0]); dom = [x for x in W if datetime.fromtimestamp(ts(x), MX).weekday() == 6]; pd_ = ts(dom[0]) if dom else None
        momento = "jue" if 0 < pr - self.now <= 4 * 3600 else "dom" if pd_ and 0 < pd_ - self.now <= 3 * 3600 else None
        if not momento: return
        clave = f"{S}-{w}-{momento}"
        if clave in (self.E.get("nflq") or []): return
        self.E.setdefault("nflq", []).append(clave)
        n = 0
        for uid in self.subs:
            try: P = (self.db.usuario(uid).get("picks") or {}).get(S) or {}
            except Exception: continue
            if not P or not any(P.values()): continue                       # nunca ha jugado la quiniela NFL
            mios = P.get(str(w)) or {}
            hechos = {k for k, v in mios.items() if isinstance(v, dict) and (v.get("su") or v.get("ats"))}
            if momento == "jue":
                if hechos: continue
                x = W[0]; hora_ = datetime.fromtimestamp(pr, MX).strftime("%-I:%M %p").lower().replace("am", "a.m.").replace("pm", "p.m.")
                t = elige(f"{clave}{uid}", [f"🏈 Te faltan tus picks de la semana {w}", f"🏈 Semana {w}: todavía no escoges", f"⏰ Hoy arranca la semana {w} y no tienes picks"])
                b = f"El primero es hoy a las {hora_}: {x['a']} en {x['h']}. Si no escoges, ese partido no cuenta."
            else:
                falta = [x for x in dom if f"{x['a']}@{x['h']}" not in hechos]
                if not falta: continue
                t = elige(f"{clave}{uid}", [f"🏈 Te faltan {len(falta)} picks del domingo", f"⏰ Domingo de NFL: te faltan {len(falta)} picks"])
                b = "Los primeros empiezan en un rato. Escoge antes de la patada de cada partido."
            self.manda(uid, "cie", t, b, "/#quiniela", f"nflq-{clave}-{uid[:8]}"); n += 1
        print(f"Quiniela NFL: recordatorio {momento} semana {w}; avisos {n}")

    def nfl_resultado(self):
        """Tu semana en la Quiniela NFL contra los picks de La Pizarra (2 dic 2026), cuando ya se jugó toda la semana (hasta 30 h después)."""
        D = self._nfl_D(); S = str(D.get("season")); G = D.get("sched") or []; LPZ = D.get("lpz") or {}
        ts = lambda x: datetime.fromisoformat(x["ko"].replace("Z", "+00:00")).timestamp()
        hechas = sorted({x["w"] for x in G} - {x["w"] for x in G if x.get("hs") is None})
        if not hechas: return
        w = hechas[-1]; W = [x for x in G if x["w"] == w]
        if self.now - max(ts(x) for x in W) > 30 * 3600 or f"{S}-{w}" in (self.E.get("nflres") or []): return
        self.E.setdefault("nflres", []).append(f"{S}-{w}")
        R = {f"{x['a']}@{x['h']}": (x["as_"], x["hs"]) for x in W}
        def califica(p, modo, k):
            a, h = k.split("@"); sa, sh = R[k]
            if modo == "ats":
                d = (sh - sa) + float(p.get("L") or 0); c = h if d > 0 else a if d < 0 else None
            else: c = h if sh > sa else a if sa > sh else None
            return None if c is None else c == p.get("t")
        n = 0
        for uid in self.subs:
            try: mios = ((self.db.usuario(uid).get("picks") or {}).get(S) or {}).get(str(w)) or {}
            except Exception: continue
            for modo in ("ats", "su"):
                yo = [califica(v[modo], modo, k) for k, v in mios.items() if k in R and isinstance(v, dict) and v.get(modo)]
                if len(yo) >= 3: break
            else: continue
            g, p = sum(1 for x in yo if x is True), sum(1 for x in yo if x is False)
            lp = [califica({"t": x.get("t"), "L": x.get("L")} if modo == "ats" else {"t": x.get("su")}, modo, k) for k, x in (LPZ.get(str(w)) or {}).items() if k in R and (x.get("t") if modo == "ats" else x.get("su"))]
            lg, ll = sum(1 for x in lp if x is True), sum(1 for x in lp if x is False)
            sem = f"{S}{w}{uid}"
            if lp and g - p > lg - ll: t = elige(sem, ["🤖 Le ganaste a La Pizarra", "🧠 Ni la computadora pudo contigo", "🏆 Humano 1, máquina 0"])
            elif lp and g - p < lg - ll: t = elige(sem, ["🤖 La Pizarra te ganó esta semana", "🤖 La máquina 1, tú 0", "😅 Te ganó la computadora"])
            elif lp: t = "🤝 Empate técnico con La Pizarra"
            else: t = f"📊 Así te fue en la semana {w}"
            b = f"Semana {w}{' con spread' if modo == 'ats' else ''}: fuiste {g}-{p}" + (f"; La Pizarra fue {lg}-{ll}." if lp else ".") + (" Semana perfecta 🔥" if p == 0 and g >= 5 else " Hay revancha el jueves." if g < p else "")
            self.manda(uid, "cie", t, b, "/#quiniela", f"nflres-{S}-{w}-{uid[:8]}"); n += 1
        print(f"Quiniela NFL: resultado de la semana {w}; avisos {n}")

    def limpia(self):
        lim = self.now - 4 * 86400
        self.E["env"] = {k: v for k, v in self.E["env"].items() if v > lim}
        self.E["vis"] = {k: v for k, v in self.E.get("vis", {}).items() if v > self.now - 86400}
        self.E["conoc"] = {k: v for k, v in self.E["conoc"].items() if v > self.now - 120 * 86400}
        self.E["mail"] = {k: v for k, v in self.E.get("mail", {}).items() if v > self.now - 21 * 86400}
        self.E["cnt"] = dict(sorted(self.E.get("cnt", {}).items())[-30:])

    def corre(self):
        try:   # marcadores en vivo del colegial (19 nov 2026)
            import cfb_vivo; cfb_vivo.corre(self)
        except Exception as e: print("Colegial en vivo:", repr(e))
        try:   # El rey del partido completo desde el minuto 1 (2 dic 2026)
            import rey_vivo; rey_vivo.corre(self, af)
        except Exception as e: print("Rey del partido:", repr(e)[:150])
        try:   # correos (13 nov 2026): le llegan también a quien no prendió los avisos al teléfono
            from correos import Correos
            C = Correos(self); C.corre()
            if C.n: self.db.guarda_estado(self.E)   # que no se repitan aunque nadie tenga avisos al teléfono
        except Exception as e: print("Correos:", repr(e))
        if not self.subs:
            print("Nadie ha activado los avisos todavía."); return
        print(f"{len(self.subs)} personas con avisos activados")
        self.bienvenida()
        try: self.social()
        except Exception as e: print("Amigos/retos:", e)
        try: self.cierres()
        except Exception as e: print("Cierres:", e)
        try: self.jd_racha()
        except Exception as e: print("Jugador del día:", repr(e)[:150])
        try: self.jd_diario()
        except Exception as e: print("Jugador del día (diario):", repr(e)[:150])
        try: self.jd_amigos()
        except Exception as e: print("Jugador del día (amigos):", repr(e)[:150])
        try: self.qmx_resultado()
        except Exception as e: print("Quiniela, resultado:", repr(e)[:150])
        try: self.qmx_ida()
        except Exception as e: print("Liguilla, ida:", repr(e)[:150])
        try: self.cfb_llave()
        except Exception as e: print("cfb_llave:", e)
        try: self.qmx_arranca()
        except Exception as e: print("qmx_arranca:", e)
        try: self.qmx_campeon()
        except Exception as e: print("Liguilla, campeón:", repr(e)[:150])
        try: self.nfl_quiniela()
        except Exception as e: print("Quiniela NFL (recordatorio):", repr(e)[:150])
        try: self.nfl_resultado()
        except Exception as e: print("Quiniela NFL (resultado):", repr(e)[:150])
        try: self.semanal()
        except Exception as e: print("Resumen semanal:", e)
        try: self.periodico()
        except Exception as e: print("Periódico:", e)
        F = self.favoritos()
        inicio = time.time(); ffc = {}
        while True:
            self.now = time.time()
            hay = False
            try:   # fantasy en vivo (24 nov 2026)
                import ff_vivo; hay |= ff_vivo.corre(self, ffc)
            except Exception as e: print("Fantasy en vivo:", repr(e)[:150])
            try: hay |= self.futbol(F, True)
            except Exception as e: print("Fútbol:", e)
            hay |= self.espn(F, "NFL", "n", "football/nfl", NFL_AB)
            hay |= self.espn(F, "NBA", "b", "basketball/nba", NBA_AB)
            self.limpia(); self.db.guarda_estado(self.E)
            if not hay or time.time() - inicio + CADA > DUR: break
            time.sleep(CADA)
        print(f"Avisos mandados: {self.nuevos} · llamadas a API-Football: {AF_N}")


# ---------- Firebase de verdad ----------
class DBFirebase:
    def __init__(self):
        import firebase_admin
        from firebase_admin import credentials, firestore
        firebase_admin.initialize_app(credentials.Certificate(json.loads(os.environ["FIREBASE_SA"])))
        self.fs, self.c = firestore, firestore.client()
    def lee_estado(self):
        return self.c.document("sistema/avisos").get().to_dict() or {}
    def guarda_estado(self, E):
        self.c.document("sistema/avisos").set(E)
    def suscriptores(self):
        R = {}
        for d in self.c.collection("avisos_tk").stream():
            x = d.to_dict() or {}
            tk = [t for t in x.get("tk") or [] if isinstance(t, str) and t]
            if tk: R[d.id] = {"tk": tk, "p": x.get("p") or {}}
        return R
    def usuario(self, uid):
        return self.c.document(f"usuarios/{uid}").get().to_dict() or {}
    def favoritos(self, uid):
        d = self.c.document(f"usuarios/{uid}").get().to_dict() or {}
        return (d.get("fav") or {}).get("eq") or {}
    def nuevos(self, col, campo, desde):
        dt = datetime.fromtimestamp(desde, timezone.utc)
        return [{"_id": d.id, **(d.to_dict() or {})} for d in self.c.collection(col).where(campo, ">", dt).stream()]
    def rango(self, col, campo, lo, hi):
        a, b = datetime.fromtimestamp(lo, timezone.utc), datetime.fromtimestamp(hi, timezone.utc)
        R = []
        for d in self.c.collection(col).where(campo, ">", a).where(campo, "<=", b).stream():
            x = d.to_dict() or {}; v = x.get(campo)
            R.append({"_id": d.id, "_ts": v.timestamp() if hasattr(v, "timestamp") else 0, **x})
        return R
    def donde(self, col, campo, op, valor):
        return [{"_id": d.id, **(d.to_dict() or {})} for d in self.c.collection(col).where(campo, op, valor).stream()]
    def comentarios(self, pid, n):
        q = self.c.collection(f"posts/{pid}/com").order_by("ts", direction=self.fs.Query.DESCENDING).limit(n)
        return [{"_id": d.id, **(d.to_dict() or {})} for d in q.stream()]
    def quita_tokens(self, uid, malos):
        self.c.document(f"avisos_tk/{uid}").update({"tk": self.fs.ArrayRemove(list(malos))})

def enviar_fcm(tokens, data):
    """Manda el aviso a cada aparato. Regresa las claves que ya no sirven (app borrada, permiso quitado) para limpiarlas."""
    from firebase_admin import messaging
    M = [messaging.Message(token=t, data={k: str(v) for k, v in data.items()},
                           webpush=messaging.WebpushConfig(headers={"Urgency": "high", "TTL": "21600"})) for t in tokens]
    malos = []
    try:
        r = messaging.send_each(M)
        for t, x in zip(tokens, r.responses):
            if not x.success:
                print("  FCM:", type(x.exception).__name__, str(x.exception)[:120])
                if isinstance(x.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError)) or "not a valid FCM registration token" in str(x.exception):
                    malos.append(t)
    except Exception as e:
        print("FCM:", e)
    return malos


if __name__ == "__main__":
    if not os.environ.get("FIREBASE_SA", "").strip():
        print("No hay FIREBASE_SA; no se mandan avisos"); raise SystemExit(0)
    Avisos(DBFirebase(), enviar_fcm).corre()
