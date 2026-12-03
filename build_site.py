"""
build_site.py — genera docs/index.html de La Pizarra con los datos más recientes.
Lo corre GitHub automáticamente (ver .github/workflows/actualizar.yml).
Para correrlo en tu compu: python3 build_site.py
"""
import nflreadpy as nfl, pandas as pd, numpy as np, json, os, math, statistics
# 30 nov 2026: nflverse a veces sube un archivo roto o a medias ("parquet: File out of specification") y tumbaba todo el build.
# Cada load_* de nflreadpy reintenta 2 veces (20 y 40 s); si sigue fallando usa la última copia buena guardada en .afcache/nflv.
def _nfl_reintenta(f):
    import functools, time as _t, hashlib as _h, polars as _pl
    @functools.wraps(f)
    def g(*a,**k):
        ruta=os.path.join(".afcache","nflv",f.__name__+"_"+_h.sha1(repr((a,sorted(k.items()))).encode()).hexdigest()[:10]+".parquet")
        for i in range(3):
            try:
                df=f(*a,**k)
                try: os.makedirs(os.path.dirname(ruta),exist_ok=True); df.write_parquet(ruta)
                except Exception: pass
                return df
            except Exception as ex:
                print(f"nflverse: {f.__name__} falló ({str(ex)[-70:]})")
                if i<2: _t.sleep(20*(i+1))
        if os.path.exists(ruta):
            print(f"nflverse: uso la última copia buena de {f.__name__}"); return _pl.read_parquet(ruta)
        raise RuntimeError(f"nflverse: {f.__name__} no se pudo bajar y no hay copia guardada")
    return g
for _n in [x for x in dir(nfl) if x.startswith("load_")]: setattr(nfl,_n,_nfl_reintenta(getattr(nfl,_n)))
S=nfl.get_current_season()
pbp=nfl.load_pbp(S).to_pandas(); pbp=pbp[pbp.season_type=="REG"]
ps=nfl.load_player_stats(S).to_pandas(); ps=ps[ps.season_type=="REG"]
schAll=nfl.load_schedules(S).to_pandas()
sch=schAll[(schAll.game_type=="REG")]
# Postemporada real (vacío casi toda la temporada; se llena solo cuando empiezan los playoffs)
POST_LBL={"WC":"Ronda de comodines","DIV":"Ronda divisional","CON":"Campeonato de conferencia","SB":"Super Bowl"}
post=schAll[schAll.game_type!="REG"].sort_values("gameday")
rank=nfl.load_ff_rankings().to_pandas()
ids=nfl.load_ff_playerids().to_pandas()
wk=int(ps.week.max())
# names
names=ps.groupby('player_id').agg(n=('player_display_name','last'),pos=('position','last'),tm=('team','last')).reset_index()
def nm(df,col):
    return df.merge(names,left_on=col,right_on='player_id',how='left')
out={}
# ---------- Fotos de jugadores de las 5 ligas europeas: Wikimedia Commons (vía Wikidata) ----------
# Igual que se probó para Liga MX: una consulta SPARQL por liga y por actualización, futbolistas de
# clubes de ese país con foto libre en Commons. Liga MX se queda con escudos (así lo prefirió Santiago).
# El emparejamiento (nombre EXACTO + club) se hace en el navegador, igual que antes.
import urllib.request, urllib.parse, time, sys
def wd_query_text(country_qid):
    return f"""SELECT ?j ?nombre ?clubLabel ?foto WHERE {{
  ?club wdt:P17 wd:{country_qid} ; wdt:P31 wd:Q476028 .
  ?j p:P54 ?st . ?st ps:P54 ?club .
  FILTER NOT EXISTS {{ ?st pq:P582 ?fin }}
  ?j wdt:P106 wd:Q937857 ; wdt:P18 ?foto ; wdt:P569 ?nac .
  FILTER(YEAR(?nac) >= 1983)
  ?j rdfs:label ?nombre . FILTER(LANG(?nombre) IN ("es","en","mul"))
  OPTIONAL {{ ?club rdfs:label ?clubLabel . FILTER(LANG(?clubLabel) = "en") }}
}}"""
def wd_photos(q):
    url="https://query.wikidata.org/sparql?format=json&query="+urllib.parse.quote(q)
    req=urllib.request.Request(url,headers={"User-Agent":"LaPizarra/1.0 (https://lapizarra.mx)","Accept":"application/sparql-results+json"})
    with urllib.request.urlopen(req,timeout=90) as r: j=json.loads(r.read().decode("utf-8"))
    P={}
    for b in j["results"]["bindings"]:
        qid=b["j"]["value"].rsplit("/",1)[-1]
        e=P.setdefault(qid,[set(),set(),None])
        e[0].add(b["nombre"]["value"])
        if "clubLabel" in b: e[1].add(b["clubLabel"]["value"])
        if not e[2]: e[2]=urllib.parse.unquote(b["foto"]["value"].rsplit("/",1)[-1])
    return [[sorted(n),sorted(c),f] for n,c,f in P.values() if f]
WD_COUNTRIES={"eng":"Q21","esp":"Q29","ita":"Q38","ger":"Q183","fra":"Q142"}
out['wd_photos']={}; out['wd_photos_q']={}
for code,qid in WD_COUNTRIES.items():
    q=wd_query_text(qid); out['wd_photos_q'][code]=q  # se manda siempre, para que el navegador la use si esto falla
    try:
        rows=wd_photos(q)
        out['wd_photos'][code]=rows
        print(f"Fotos {code}: {len(rows)} futbolistas con foto libre")
    except Exception as ex:
        print(f"Fotos {code}: no se pudo consultar Wikidata desde GitHub (la página lo intentará desde el navegador):",ex)
        out['wd_photos'][code]=[]

out['nfl_post']=[dict(round=POST_LBL.get(r.game_type,r.game_type),home=r.home_team,away=r.away_team,
    hs=int(r.home_score) if pd.notna(r.home_score) else None,as_=int(r.away_score) if pd.notna(r.away_score) else None,
    date=str(r.gameday)) for r in post.itertuples()]

# ---------- Palmarés histórico: campeonatos de liga por equipo ----------
# Datos fijos (no se pueden traer en vivo de ESPN): tomados y cruzados de Wikipedia
# ("List of Mexican/English/Spanish/Italian/German/French football champions",
# "List of Super Bowl champions"), sep 2026. Solo títulos de LIGA (no copas ni torneos
# internacionales). Se actualiza a mano cuando corresponda: al final de cada temporada.
PALMARES = {
  "nfl": [("Patriots",6),("Steelers",6),("49ers",5),("Cowboys",5),("Packers",4),("Giants",4),
    ("Chiefs",4),("Broncos",3),("Raiders",3),("Commanders",3),("Dolphins",2),("Ravens",2),
    ("Colts",2),("Rams",2),("Eagles",2),("Buccaneers",2),("Seahawks",2),("Bears",1),
    ("Jets",1),("Saints",1)],
  "mx": [("América",16),("Guadalajara",12),("Toluca",12),("Cruz Azul",10),("Tigres UANL",8),
    ("León",8),("Pumas UNAM",7),("Pachuca",7),("Santos Laguna",6),("Monterrey",5),
    ("Atlante",3),("Atlas",3),("Necaxa",3),("Puebla",2),("Zacatepec",2),("Veracruz",2),
    ("Tijuana",1),("Morelia",1),("Tecos",1),("Oro",1),("Tampico",1),("Marte",1),
    ("Asturias",1),("Real España",1)],
  "eng": [("Liverpool",20),("Manchester United",20),("Arsenal",14),("Manchester City",10),
    ("Everton",9),("Aston Villa",7),("Sunderland",6),("Chelsea",6),("Sheffield Wednesday",4),
    ("Newcastle United",4),("Blackburn Rovers",3),("Huddersfield Town",3),("Wolverhampton Wanderers",3),
    ("Leeds United",3),("Preston North End",2),("Burnley",2),("Portsmouth",2),("Tottenham Hotspur",2),
    ("Derby County",2),("Sheffield United",1),("West Bromwich Albion",1),("Ipswich Town",1),
    ("Nottingham Forest",1),("Leicester City",1)],
  "esp": [("Real Madrid",36),("Barcelona",29),("Atlético Madrid",11),("Athletic Bilbao",8),
    ("Valencia",6),("Real Sociedad",2),("Deportivo La Coruña",1),("Sevilla",1),("Real Betis",1)],
  "ita": [("Juventus",36),("Inter Milan",21),("Milan",19),("Genoa",9),("Torino",7),("Bologna",7),
    ("Pro Vercelli",7),("Napoli",4),("Roma",3),("Lazio",2),("Fiorentina",2),("Casale",1),
    ("Novese",1),("Cagliari",1),("Hellas Verona",1),("Sampdoria",1)],
  "ger": [("Bayern Munich",35),("1. FC Nürnberg",9),("Borussia Dortmund",8),("Schalke 04",7),
    ("Hamburger SV",6),("VfB Stuttgart",5),("Borussia Mönchengladbach",5),("Werder Bremen",4),
    ("1. FC Kaiserslautern",4),("1. FC Köln",3),("Lokomotive Leipzig",3),("Greuther Fürth",3),
    ("Hertha BSC",2),("Viktoria Berlin",2),("Dresdner SC",2),("Hannover 96",2),("Bayer Leverkusen",1),
    ("Karlsruher FV",1),("Holstein Kiel",1),("1860 Munich",1),("Fortuna Düsseldorf",1),
    ("Eintracht Frankfurt",1),("VfL Wolfsburg",1),("Freiburger FC",1),("VfR Mannheim",1),
    ("Rot-Weiss Essen",1),("Eintracht Braunschweig",1)],
  "fra": [("Paris Saint-Germain",14),("Marseille",10),("Saint-Étienne",10),("Monaco",8),("Nantes",8),
    ("Lyon",7),("Bordeaux",6),("Lille",6),("Reims",6),("Standard Athletic Club",5),("RC Roubaix",5),
    ("Nice",4),("Stade Helvétique",3),("Le Havre",3),("RC Paris",2),("Sochaux",2),("Sète",2),
    ("Lens",1),("Strasbourg",1),("Auxerre",1),("Montpellier",1)],
}
# Champions League (Copa de Europa + Champions): títulos por club. Fuente: Wikipedia "List of European Cup
# and UEFA Champions League finals" (actualizada con la final de 2026), cruzada con UEFA.com.
PALMARES['ucl']=[("Real Madrid",15),("Milan",7),("Bayern Munich",6),("Liverpool",6),("Barcelona",5),("Ajax",4),
    ("Inter",3),("Manchester United",3),("Juventus",2),("Benfica",2),("Chelsea",2),("Paris Saint-Germain",2),
    ("Nottingham Forest",2),("Porto",2),("Borussia Dortmund",1),("Celtic",1),("Hamburgo",1),("Steaua București",1),
    ("Olympique de Marsella",1),("Manchester City",1),("Feyenoord",1),("Aston Villa",1),("PSV Eindhoven",1),("Estrella Roja",1)]
# Europa League (Copa UEFA desde 1971-72 + Europa League) y Conference League: títulos por club (con las finales de 2026:
# Aston Villa 3-0 Freiburg en Estambul; Crystal Palace 1-0 Rayo Vallecano en Leipzig).
PALMARES['uel']=[("Sevilla",7),("Inter",3),("Liverpool",3),("Juventus",3),("Atlético de Madrid",3),("Tottenham",3),
    ("Feyenoord",2),("Borussia Mönchengladbach",2),("Eintracht Frankfurt",2),("IFK Göteborg",2),("Real Madrid",2),("Parma",2),("Porto",2),("Chelsea",2),
    ("PSV Eindhoven",1),("Ipswich Town",1),("Anderlecht",1),("Bayer Leverkusen",1),("Napoli",1),("Ajax",1),("Bayern Munich",1),("Schalke 04",1),
    ("Galatasaray",1),("Valencia",1),("CSKA Moscú",1),("Zenit",1),("Shakhtar Donetsk",1),("Manchester United",1),("Villarreal",1),("Atalanta",1),("Aston Villa",1)]
PALMARES['uecl']=[("Roma",1),("West Ham",1),("Olympiacos",1),("Chelsea",1),("Crystal Palace",1)]
out['palmares']=PALMARES

# Historia de la Liga MX (era profesional, desde 1943-44). Una fila por temporada o torneo:
# (temporada, campeón, subcampeón, final, [(goleador, club), ...], goles)
# final = "" cuando se decidió por puntos. goles = None cuando las fuentes no coinciden en la cifra.
# Fuentes: RSSSF "Mexico - List of Champions" y "List of Topscorers", cruzadas con Wikipedia
# ("List of Mexican football champions", "List of Mexican league top scorers"); Apertura 2025 y
# Clausura 2026 confirmados en prensa (Excélsior, Mediotiempo, TUDN). Actualizar a mano cada torneo.
HIST_MX = [
  ("1943-44","Asturias","Real España","4-1 en partido de desempate",[("Isidro Lángara","Real España")],27),
  ("1944-45","Real España","Puebla","",[("Roberto Aballay","Asturias")],40),
  ("1945-46","Veracruz","Atlante","",[("Isidro Lángara","Real España")],40),
  ("1946-47","Atlante","León","",[("Adalberto López","León")],None),
  ("1947-48","León","Oro","2-0 en partido de desempate",[("Adalberto López","León")],None),
  ("1948-49","León","Atlas","",[("Adalberto López","León")],None),
  ("1949-50","Veracruz","Atlante","",[("Julio Ayllón","Veracruz")],30),
  ("1950-51","Atlas","Atlante","",[("Horacio Casarín","Necaxa")],17),
  ("1951-52","León","Guadalajara","",[("Adalberto López","Oro")],None),
  ("1952-53","Tampico","Zacatepec","",[("Julio Quiñones","Necaxa")],14),
  ("1953-54","Marte","Oro","",[("Juan Carlos Carrera","Oro"),("Julio María Palleiro","Necaxa")],21),
  ("1954-55","Zacatepec","Guadalajara","",[("Julio María Palleiro","Necaxa")],19),
  ("1955-56","León","Oro","4-2 en partido de desempate",[("Héctor Hernández","Oro")],25),
  ("1956-57","Guadalajara","Toluca","",[("Crescencio Gutiérrez","Guadalajara")],19),
  ("1957-58","Zacatepec","Toluca","",[("Carlos Lara","Zacatepec")],19),
  ("1958-59","Guadalajara","León","",[("Eduardo González Palmer","América")],None),
  ("1959-60","Guadalajara","América","",[("Roberto Rolando","Tampico")],22),
  ("1960-61","Guadalajara","Oro","",[("Carlos Lara","Zacatepec")],22),
  ("1961-62","Guadalajara","América","",[("Salvador Reyes","Guadalajara"),("Carlos Lara","Zacatepec")],21),
  ("1962-63","Oro","Guadalajara","",[("Amaury Epaminondas","Oro")],19),
  ("1963-64","Guadalajara","América","",[("Alberto Etcheverry","Pumas UNAM")],20),
  ("1964-65","Guadalajara","Oro","",[("Amaury Epaminondas","Oro")],21),
  ("1965-66","América","Atlas","",[("José Alves «Zague»","América")],20),
  ("1966-67","Toluca","América","",[("Amaury Epaminondas","Toluca")],21),
  ("1967-68","Toluca","Pumas UNAM","",[("Bernardo Hernández","Atlante")],19),
  ("1968-69","Cruz Azul","Guadalajara","",[("Luis Estrada","León")],24),
  ("1969-70","Guadalajara","Cruz Azul","",[("Vicente Pereda","Toluca")],20),
  ("México 70","Cruz Azul","Guadalajara","",[("Sergio Anaya","León")],None),
  ("1970-71","América","Toluca","2-0 global",[("Enrique Borja","América")],20),
  ("1971-72","Cruz Azul","América","4-1",[("Enrique Borja","América")],26),
  ("1972-73","Cruz Azul","León","1-1 global; 2-1 en desempate",[("Enrique Borja","América")],24),
  ("1973-74","Cruz Azul","Atlético Español","4-2 global",[("Osvaldo Castro","América")],26),
  ("1974-75","Toluca","León","Grupo final",[("Horacio López Salgado","Cruz Azul")],25),
  ("1975-76","América","Leones Negros UdeG","4-0 global",[("Cabinho","Pumas UNAM")],29),
  ("1976-77","Pumas UNAM","Leones Negros UdeG","1-0 global",[("Cabinho","Pumas UNAM")],34),
  ("1977-78","Tigres UANL","Pumas UNAM","3-1 global",[("Cabinho","Pumas UNAM")],33),
  ("1978-79","Cruz Azul","Pumas UNAM","2-0 global",[("Cabinho","Pumas UNAM"),("Hugo Sánchez","Pumas UNAM")],26),
  ("1979-80","Cruz Azul","Tigres UANL","4-3 global",[("Cabinho","Atlante")],30),
  ("1980-81","Pumas UNAM","Cruz Azul","4-2 global",[("Cabinho","Atlante")],29),
  ("1981-82","Tigres UANL","Atlante","2-2 global (3-1 en penales)",[("Cabinho","Atlante")],32),
  ("1982-83","Puebla","Guadalajara","2-2 global (7-6 en penales)",[("Norberto Outes","América")],22),
  ("1983-84","América","Guadalajara","5-3 global",[("Norberto Outes","Necaxa")],28),
  ("1984-85","América","Pumas UNAM","1-1 global; 3-1 en desempate",[("Cabinho","León")],23),
  ("Prode 85","América","Tampico Madero","5-4 global (tiempo extra)",[("Sergio Lira","Tampico Madero")],10),
  ("México 86","Monterrey","Tampico Madero","3-2 global (tiempo extra)",[("Sergio Lira","Tampico Madero"),("Francisco Javier Cruz","Monterrey")],14),
  ("1986-87","Guadalajara","Cruz Azul","4-2 global",[("José Luis Zalazar","Tecos")],23),
  ("1987-88","América","Pumas UNAM","4-2 global",[("Luis Flores","Pumas UNAM")],24),
  ("1988-89","América","Cruz Azul","5-4 global",[("Sergio Lira","Tampico Madero")],29),
  ("1989-90","Puebla","Leones Negros UdeG","6-4 global",[("Jorge Comas","Veracruz")],26),
  ("1990-91","Pumas UNAM","América","3-3 global (gol de visitante)",[("Luis García","Pumas UNAM")],None),
  ("1991-92","León","Puebla","2-0 global (tiempo extra)",[("Luis García","Pumas UNAM")],None),
  ("1992-93","Atlante","Monterrey","4-0 global",[("Ivo Basay","Necaxa")],27),
  ("1993-94","Tecos","Santos Laguna","2-1 global (tiempo extra)",[("Carlos Hermosillo","Cruz Azul")],27),
  ("1994-95","Necaxa","Cruz Azul","3-1 global",[("Carlos Hermosillo","Cruz Azul")],35),
  ("1995-96","Necaxa","Celaya","1-1 global (gol de visitante)",[("Carlos Hermosillo","Cruz Azul")],26),
  ("Invierno 1996","Santos Laguna","Necaxa","4-3 global",[("Carlos Muñoz","Puebla")],15),
  ("Verano 1997","Guadalajara","Toros Neza","7-2 global",[("Lorenzo Sáez","Pachuca"),("Gabriel Caballero","Santos Laguna")],12),
  ("Invierno 1997","Cruz Azul","León","2-1 global (gol de oro)",[("Luis García","Atlante")],12),
  ("Verano 1998","Toluca","Necaxa","6-4 global",[("José Cardozo","Toluca")],13),
  ("Invierno 1998","Necaxa","Guadalajara","2-0 global",[("Cuauhtémoc Blanco","América")],16),
  ("Verano 1999","Toluca","Atlas","5-5 global (5-4 en penales)",[("José Cardozo","Toluca")],15),
  ("Invierno 1999","Pachuca","Cruz Azul","3-2 global (gol de oro)",[("Jesús Olalde","Pumas UNAM")],15),
  ("Verano 2000","Toluca","Santos Laguna","7-1 global",[("Agustín Delgado","Necaxa"),("Sebastián Abreu","Tecos"),("Everaldo Begines","León")],14),
  ("Invierno 2000","Morelia","Toluca","3-3 global (5-4 en penales)",[("Jared Borgetti","Santos Laguna")],17),
  ("Verano 2001","Santos Laguna","Pachuca","4-3 global",[("Jared Borgetti","Santos Laguna")],13),
  ("Invierno 2001","Pachuca","Tigres UANL","3-1 global",[("Martín Rodríguez","Irapuato")],12),
  ("Verano 2002","América","Necaxa","3-2 global (gol de oro)",[("Sebastián Abreu","Cruz Azul")],19),
  ("Apertura 2002","Toluca","Morelia","4-2 global",[("José Cardozo","Toluca")],29),
  ("Clausura 2003","Monterrey","Morelia","3-1 global",[("José Cardozo","Toluca")],21),
  ("Apertura 2003","Pachuca","Tigres UANL","3-2 global",[("Luis Gabriel Rey","Atlante")],15),
  ("Clausura 2004","Pumas UNAM","Guadalajara","1-1 global (5-4 en penales)",[("Andrés Silvera","Tigres UANL"),("Bruno Marioni","Pumas UNAM")],16),
  ("Apertura 2004","Pumas UNAM","Monterrey","3-1 global",[("Guillermo Franco","Monterrey")],15),
  ("Clausura 2005","América","Tecos","7-4 global",[("Matías Vuoso","Santos Laguna")],15),
  ("Apertura 2005","Toluca","Monterrey","6-3 global",[("Matías Vuoso","Santos Laguna"),("Walter Gaitán","Tigres UANL"),("Kléber Pereira","América"),("Sebastián Abreu","Dorados")],11),
  ("Clausura 2006","Pachuca","San Luis","1-0 global",[("Sebastián Abreu","Dorados"),("Salvador Cabañas","Jaguares")],11),
  ("Apertura 2006","Guadalajara","Toluca","3-2 global",[("Bruno Marioni","Toluca")],11),
  ("Clausura 2007","Pachuca","América","3-2 global",[("Omar Bravo","Guadalajara")],11),
  ("Apertura 2007","Atlante","Pumas UNAM","2-1 global",[("Alfredo Moreno","San Luis")],18),
  ("Clausura 2008","Santos Laguna","Cruz Azul","3-2 global",[("Humberto Suazo","Monterrey")],13),
  ("Apertura 2008","Toluca","Cruz Azul","2-2 global (7-6 en penales)",[("Héctor Mancilla","Toluca")],11),
  ("Clausura 2009","Pumas UNAM","Pachuca","3-2 global (tiempo extra)",[("Héctor Mancilla","Toluca")],14),
  ("Apertura 2009","Monterrey","Cruz Azul","6-4 global",[("Emanuel Villa","Cruz Azul")],17),
  ("Bicentenario 2010","Toluca","Santos Laguna","2-2 global (4-3 en penales)",[("Javier Hernández","Guadalajara"),("Johan Fano","Atlante"),("Hérculez Gómez","Puebla")],10),
  ("Apertura 2010","Monterrey","Santos Laguna","5-3 global",[("Christian Benítez","Santos Laguna")],14),
  ("Clausura 2011","Pumas UNAM","Morelia","3-2 global",[("Ángel Reyna","América")],13),
  ("Apertura 2011","Tigres UANL","Santos Laguna","4-1 global",[("Iván Alonso","Toluca")],11),
  ("Clausura 2012","Santos Laguna","Monterrey","3-2 global",[("Iván Alonso","Toluca"),("Christian Benítez","América")],14),
  ("Apertura 2012","Tijuana","Toluca","4-1 global",[("Christian Benítez","América"),("Esteban Paredes","Atlante")],11),
  ("Clausura 2013","América","Cruz Azul","2-2 global (4-2 en penales)",[("Christian Benítez","América")],None),
  ("Apertura 2013","León","América","5-1 global",[("Pablo Velázquez","Toluca")],12),
  ("Clausura 2014","León","Pachuca","4-3 global (tiempo extra)",[("Enner Valencia","Pachuca")],12),
  ("Apertura 2014","América","Tigres UANL","3-1 global",[("Mauro Boselli","León"),("Camilo Sanvezzo","Querétaro")],12),
  ("Clausura 2015","Santos Laguna","Querétaro","5-3 global",[("Dorlan Pabón","Monterrey")],10),
  ("Apertura 2015","Tigres UANL","Pumas UNAM","4-4 global (4-2 en penales)",[("Mauro Boselli","León"),("Emanuel Villa","Querétaro")],13),
  ("Clausura 2016","Pachuca","Monterrey","2-1 global",[("André-Pierre Gignac","Tigres UANL")],13),
  ("Apertura 2016","Tigres UANL","América","2-2 global (3-0 en penales)",[("Dayro Moreno","Tijuana"),("Raúl Ruidíaz","Morelia")],11),
  ("Clausura 2017","Guadalajara","Tigres UANL","4-3 global",[("Raúl Ruidíaz","Morelia")],9),
  ("Apertura 2017","Tigres UANL","Monterrey","3-2 global",[("Mauro Boselli","León"),("Avilés Hurtado","Monterrey")],11),
  ("Clausura 2018","Santos Laguna","Toluca","3-2 global",[("Djaniny","Santos Laguna")],14),
  ("Apertura 2018","América","Cruz Azul","2-0 global",[("André-Pierre Gignac","Tigres UANL")],14),
  ("Clausura 2019","Tigres UANL","León","1-0 global",[("Ángel Mena","León")],14),
  ("Apertura 2019","Monterrey","América","3-3 global (4-2 en penales)",[("Mauro Quiroga","Necaxa"),("Alan Pulido","Guadalajara")],12),
  ("Clausura 2020",None,None,"Cancelado por la pandemia",[],None),
  ("Guardianes 2020","León","Pumas UNAM","3-1 global",[("Jonathan Rodríguez","Cruz Azul")],12),
  ("Guardianes 2021","Cruz Azul","Santos Laguna","2-1 global",[("Alexis Canelo","Toluca")],11),
  ("Apertura 2021","Atlas","León","3-3 global (4-3 en penales)",[("Nicolás López","Tigres UANL"),("Germán Berterame","San Luis")],9),
  ("Clausura 2022","Atlas","Pachuca","3-2 global",[("André-Pierre Gignac","Tigres UANL")],11),
  ("Apertura 2022","Pachuca","Toluca","8-2 global",[("Nicolás Ibáñez","Pachuca")],11),
  ("Clausura 2023","Tigres UANL","Guadalajara","3-2 global (tiempo extra)",[("Henry Martín","América")],14),
  ("Apertura 2023","América","Tigres UANL","4-1 global (tiempo extra)",[("Harold Preciado","Santos Laguna")],11),
  ("Clausura 2024","América","Cruz Azul","2-1 global",[("Uriel Antuna","Cruz Azul"),("Salomón Rondón","Pachuca"),("Diber Cambindo","Necaxa"),("Federico Viñas","León")],8),
  ("Apertura 2024","América","Monterrey","3-2 global",[("Paulinho","Toluca")],13),
  ("Clausura 2025","Toluca","América","2-0 global",[("Paulinho","Toluca"),("Uroš Đurđević","Atlas"),("Raúl Zúñiga","Tijuana")],12),
  ("Apertura 2025","Toluca","Tigres UANL","2-2 global (9-8 en penales)",[("Paulinho","Toluca"),("Armando González","Guadalajara"),("João Pedro","San Luis")],12),
  ("Clausura 2026","Cruz Azul","Pumas UNAM","2-1 global",[("João Pedro","San Luis")],14),
]

# Historia por temporada, una lista por competencia (misma clave que LEAGUES en la página).
# Para agregar otra liga: HISTORIA['eng']=HIST_ENG, etc.
# Historia de la NFL (1920 a hoy). (temporada, campeón, subcampeón, final, [(MVP, equipo), ...], None)
# 1920-1932: campeón por récord; 1933-1965: Juego de Campeonato de la NFL; 1966 en adelante: Super Bowl
# (la temporada es el año en que empieza; el Super Bowl se juega en febrero del año siguiente).
# MVP de AP desde 1957 (en 1960 AP no lo entregó; en 1997 y 2003 fue compartido).
# Fuentes: Wikipedia "List of NFL champions (1920–1969)", Topend Sports "Super Bowl Winners List",
# Bleacher Nation "NFL MVP Winners" (cruzado con los récords de MVP de Pro Football Reference).
_SB=["I","II","III","IV","V","VI","VII","VIII","IX","X","XI","XII","XIII","XIV","XV","XVI","XVII","XVIII","XIX","XX",
     "XXI","XXII","XXIII","XXIV","XXV","XXVI","XXVII","XXVIII","XXIX","XXX","XXXI","XXXII","XXXIII","XXXIV","XXXV",
     "XXXVI","XXXVII","XXXVIII","XXXIX","XL","XLI","XLII","XLIII","XLIV","XLV","XLVI","XLVII","XLVIII","XLIX","50",
     "LI","LII","LIII","LIV","LV","LVI","LVII","LVIII","LIX","LX"]
_PRE=[("1920","Akron Pros","Decatur Staleys",""),("1921","Chicago Staleys","Buffalo All-Americans",""),
  ("1922","Canton Bulldogs","Chicago Bears",""),("1923","Canton Bulldogs","Chicago Bears",""),
  ("1924","Cleveland Bulldogs","Chicago Bears",""),("1925","Chicago Cardinals","Pottsville Maroons",""),
  ("1926","Frankford Yellow Jackets","Chicago Bears",""),("1927","New York Giants","Green Bay Packers",""),
  ("1928","Providence Steam Roller","Frankford Yellow Jackets",""),("1929","Green Bay Packers","New York Giants",""),
  ("1930","Green Bay Packers","New York Giants",""),("1931","Green Bay Packers","Portsmouth Spartans",""),
  ("1932","Chicago Bears","Green Bay Packers",""),
  ("1933","Chicago Bears","New York Giants","23-21"),("1934","New York Giants","Chicago Bears","30-13"),
  ("1935","Detroit Lions","New York Giants","26-7"),("1936","Green Bay Packers","Boston Redskins","21-6"),
  ("1937","Washington","Chicago Bears","28-21"),("1938","New York Giants","Green Bay Packers","23-17"),
  ("1939","Green Bay Packers","New York Giants","27-0"),("1940","Chicago Bears","Washington","73-0"),
  ("1941","Chicago Bears","New York Giants","37-9"),("1942","Washington","Chicago Bears","14-6"),
  ("1943","Chicago Bears","Washington","41-21"),("1944","Green Bay Packers","New York Giants","14-7"),
  ("1945","Cleveland Rams","Washington","15-14"),("1946","Chicago Bears","New York Giants","24-14"),
  ("1947","Chicago Cardinals","Philadelphia Eagles","28-21"),("1948","Philadelphia Eagles","Chicago Cardinals","7-0"),
  ("1949","Philadelphia Eagles","Los Angeles Rams","14-0"),("1950","Cleveland Browns","Los Angeles Rams","30-28"),
  ("1951","Los Angeles Rams","Cleveland Browns","24-17"),("1952","Detroit Lions","Cleveland Browns","17-7"),
  ("1953","Detroit Lions","Cleveland Browns","17-16"),("1954","Cleveland Browns","Detroit Lions","56-10"),
  ("1955","Cleveland Browns","Los Angeles Rams","38-14"),("1956","New York Giants","Chicago Bears","47-7"),
  ("1957","Detroit Lions","Cleveland Browns","59-14"),("1958","Baltimore Colts","New York Giants","23-17"),
  ("1959","Baltimore Colts","New York Giants","31-16"),("1960","Philadelphia Eagles","Green Bay Packers","17-13"),
  ("1961","Green Bay Packers","New York Giants","37-0"),("1962","Green Bay Packers","New York Giants","16-7"),
  ("1963","Chicago Bears","New York Giants","14-10"),("1964","Cleveland Browns","Baltimore Colts","27-0"),
  ("1965","Green Bay Packers","Cleveland Browns","23-12")]
_SBR=[("Green Bay Packers","Kansas City Chiefs","35-10"),("Green Bay Packers","Oakland Raiders","33-14"),
  ("New York Jets","Baltimore Colts","16-7"),("Kansas City Chiefs","Minnesota Vikings","23-7"),
  ("Baltimore Colts","Dallas Cowboys","16-13"),("Dallas Cowboys","Miami Dolphins","24-3"),
  ("Miami Dolphins","Washington","14-7"),("Miami Dolphins","Minnesota Vikings","24-7"),
  ("Pittsburgh Steelers","Minnesota Vikings","16-6"),("Pittsburgh Steelers","Dallas Cowboys","21-17"),
  ("Oakland Raiders","Minnesota Vikings","32-14"),("Dallas Cowboys","Denver Broncos","27-10"),
  ("Pittsburgh Steelers","Dallas Cowboys","35-31"),("Pittsburgh Steelers","Los Angeles Rams","31-19"),
  ("Oakland Raiders","Philadelphia Eagles","27-10"),("San Francisco 49ers","Cincinnati Bengals","26-21"),
  ("Washington","Miami Dolphins","27-17"),("Los Angeles Raiders","Washington","38-9"),
  ("San Francisco 49ers","Miami Dolphins","38-16"),("Chicago Bears","New England Patriots","46-10"),
  ("New York Giants","Denver Broncos","39-20"),("Washington","Denver Broncos","42-10"),
  ("San Francisco 49ers","Cincinnati Bengals","20-16"),("San Francisco 49ers","Denver Broncos","55-10"),
  ("New York Giants","Buffalo Bills","20-19"),("Washington","Buffalo Bills","37-24"),
  ("Dallas Cowboys","Buffalo Bills","52-17"),("Dallas Cowboys","Buffalo Bills","30-13"),
  ("San Francisco 49ers","San Diego Chargers","49-26"),("Dallas Cowboys","Pittsburgh Steelers","27-17"),
  ("Green Bay Packers","New England Patriots","35-21"),("Denver Broncos","Green Bay Packers","31-24"),
  ("Denver Broncos","Atlanta Falcons","34-19"),("St. Louis Rams","Tennessee Titans","23-16"),
  ("Baltimore Ravens","New York Giants","34-7"),("New England Patriots","St. Louis Rams","20-17"),
  ("Tampa Bay Buccaneers","Oakland Raiders","48-21"),("New England Patriots","Carolina Panthers","32-29"),
  ("New England Patriots","Philadelphia Eagles","24-21"),("Pittsburgh Steelers","Seattle Seahawks","21-10"),
  ("Indianapolis Colts","Chicago Bears","29-17"),("New York Giants","New England Patriots","17-14"),
  ("Pittsburgh Steelers","Arizona Cardinals","27-23"),("New Orleans Saints","Indianapolis Colts","31-17"),
  ("Green Bay Packers","Pittsburgh Steelers","31-25"),("New York Giants","New England Patriots","21-17"),
  ("Baltimore Ravens","San Francisco 49ers","34-31"),("Seattle Seahawks","Denver Broncos","43-8"),
  ("New England Patriots","Seattle Seahawks","28-24"),("Denver Broncos","Carolina Panthers","24-10"),
  ("New England Patriots","Atlanta Falcons","34-28"),("Philadelphia Eagles","New England Patriots","41-33"),
  ("New England Patriots","Los Angeles Rams","13-3"),("Kansas City Chiefs","San Francisco 49ers","31-20"),
  ("Tampa Bay Buccaneers","Kansas City Chiefs","31-9"),("Los Angeles Rams","Cincinnati Bengals","23-20"),
  ("Kansas City Chiefs","Philadelphia Eagles","38-35"),("Kansas City Chiefs","San Francisco 49ers","25-22"),
  ("Philadelphia Eagles","Kansas City Chiefs","40-22"),("Seattle Seahawks","New England Patriots","29-13")]
_MVP={1957:[("Jim Brown","Cleveland Browns")],1958:[("Jim Brown","Cleveland Browns")],1959:[("Johnny Unitas","Baltimore Colts")],
  1961:[("Paul Hornung","Green Bay Packers")],1962:[("Jim Taylor","Green Bay Packers")],1963:[("Y. A. Tittle","New York Giants")],
  1964:[("Johnny Unitas","Baltimore Colts")],1965:[("Jim Brown","Cleveland Browns")],1966:[("Bart Starr","Green Bay Packers")],
  1967:[("Johnny Unitas","Baltimore Colts")],1968:[("Earl Morrall","Baltimore Colts")],1969:[("Roman Gabriel","Los Angeles Rams")],
  1970:[("John Brodie","San Francisco 49ers")],1971:[("Alan Page","Minnesota Vikings")],1972:[("Larry Brown","Washington")],
  1973:[("O. J. Simpson","Buffalo Bills")],1974:[("Ken Stabler","Oakland Raiders")],1975:[("Fran Tarkenton","Minnesota Vikings")],
  1976:[("Bert Jones","Baltimore Colts")],1977:[("Walter Payton","Chicago Bears")],1978:[("Terry Bradshaw","Pittsburgh Steelers")],
  1979:[("Earl Campbell","Houston Oilers")],1980:[("Brian Sipe","Cleveland Browns")],1981:[("Ken Anderson","Cincinnati Bengals")],
  1982:[("Mark Moseley","Washington")],1983:[("Joe Theismann","Washington")],1984:[("Dan Marino","Miami Dolphins")],
  1985:[("Marcus Allen","Los Angeles Raiders")],1986:[("Lawrence Taylor","New York Giants")],1987:[("John Elway","Denver Broncos")],
  1988:[("Boomer Esiason","Cincinnati Bengals")],1989:[("Joe Montana","San Francisco 49ers")],1990:[("Joe Montana","San Francisco 49ers")],
  1991:[("Thurman Thomas","Buffalo Bills")],1992:[("Steve Young","San Francisco 49ers")],1993:[("Emmitt Smith","Dallas Cowboys")],
  1994:[("Steve Young","San Francisco 49ers")],1995:[("Brett Favre","Green Bay Packers")],1996:[("Brett Favre","Green Bay Packers")],
  1997:[("Brett Favre","Green Bay Packers"),("Barry Sanders","Detroit Lions")],1998:[("Terrell Davis","Denver Broncos")],
  1999:[("Kurt Warner","St. Louis Rams")],2000:[("Marshall Faulk","St. Louis Rams")],2001:[("Kurt Warner","St. Louis Rams")],
  2002:[("Rich Gannon","Oakland Raiders")],2003:[("Peyton Manning","Indianapolis Colts"),("Steve McNair","Tennessee Titans")],
  2004:[("Peyton Manning","Indianapolis Colts")],2005:[("Shaun Alexander","Seattle Seahawks")],2006:[("LaDainian Tomlinson","San Diego Chargers")],
  2007:[("Tom Brady","New England Patriots")],2008:[("Peyton Manning","Indianapolis Colts")],2009:[("Peyton Manning","Indianapolis Colts")],
  2010:[("Tom Brady","New England Patriots")],2011:[("Aaron Rodgers","Green Bay Packers")],2012:[("Adrian Peterson","Minnesota Vikings")],
  2013:[("Peyton Manning","Denver Broncos")],2014:[("Aaron Rodgers","Green Bay Packers")],2015:[("Cam Newton","Carolina Panthers")],
  2016:[("Matt Ryan","Atlanta Falcons")],2017:[("Tom Brady","New England Patriots")],2018:[("Patrick Mahomes","Kansas City Chiefs")],
  2019:[("Lamar Jackson","Baltimore Ravens")],2020:[("Aaron Rodgers","Green Bay Packers")],2021:[("Aaron Rodgers","Green Bay Packers")],
  2022:[("Patrick Mahomes","Kansas City Chiefs")],2023:[("Lamar Jackson","Baltimore Ravens")],2024:[("Josh Allen","Buffalo Bills")],
  2025:[("Matthew Stafford","Los Angeles Rams")]}
HIST_NFL=[]
for (t,c,s,f) in _PRE:
    y=int(t); fin=("Juego de campeonato: "+f) if f else "Por récord de la temporada"
    HIST_NFL.append((t,c,s,fin,_MVP.get(y,[]),None))
for i,(c,s,f) in enumerate(_SBR):
    y=1966+i; HIST_NFL.append((str(y),c,s,f"Super Bowl {_SB[i]}: {f}",_MVP.get(y,[]),None))

# Premios de AP por temporada: año -> (jugador, equipo). Fuente: Wikipedia "AP NFL Offensive/Defensive
# Player of the Year" (cada año respaldado por la nota de AP de esa fecha; lista de ganadores múltiples coherente).
_OPOY={1972:("Larry Brown","Washington"),1973:("O. J. Simpson","Buffalo Bills"),1974:("Ken Stabler","Oakland Raiders"),
 1975:("Fran Tarkenton","Minnesota Vikings"),1976:("Bert Jones","Baltimore Colts"),1977:("Walter Payton","Chicago Bears"),
 1978:("Earl Campbell","Houston Oilers"),1979:("Earl Campbell","Houston Oilers"),1980:("Earl Campbell","Houston Oilers"),
 1981:("Ken Anderson","Cincinnati Bengals"),1982:("Dan Fouts","San Diego Chargers"),1983:("Joe Theismann","Washington"),
 1984:("Dan Marino","Miami Dolphins"),1985:("Marcus Allen","Los Angeles Raiders"),1986:("Eric Dickerson","Los Angeles Rams"),
 1987:("Jerry Rice","San Francisco 49ers"),1988:("Roger Craig","San Francisco 49ers"),1989:("Joe Montana","San Francisco 49ers"),
 1990:("Warren Moon","Houston Oilers"),1991:("Thurman Thomas","Buffalo Bills"),1992:("Steve Young","San Francisco 49ers"),
 1993:("Jerry Rice","San Francisco 49ers"),1994:("Barry Sanders","Detroit Lions"),1995:("Brett Favre","Green Bay Packers"),
 1996:("Terrell Davis","Denver Broncos"),1997:("Barry Sanders","Detroit Lions"),1998:("Terrell Davis","Denver Broncos"),
 1999:("Marshall Faulk","St. Louis Rams"),2000:("Marshall Faulk","St. Louis Rams"),2001:("Marshall Faulk","St. Louis Rams"),
 2002:("Priest Holmes","Kansas City Chiefs"),2003:("Jamal Lewis","Baltimore Ravens"),2004:("Peyton Manning","Indianapolis Colts"),
 2005:("Shaun Alexander","Seattle Seahawks"),2006:("LaDainian Tomlinson","San Diego Chargers"),2007:("Tom Brady","New England Patriots"),
 2008:("Drew Brees","New Orleans Saints"),2009:("Chris Johnson","Tennessee Titans"),2010:("Tom Brady","New England Patriots"),
 2011:("Drew Brees","New Orleans Saints"),2012:("Adrian Peterson","Minnesota Vikings"),2013:("Peyton Manning","Denver Broncos"),
 2014:("DeMarco Murray","Dallas Cowboys"),2015:("Cam Newton","Carolina Panthers"),2016:("Matt Ryan","Atlanta Falcons"),
 2017:("Todd Gurley","Los Angeles Rams"),2018:("Patrick Mahomes","Kansas City Chiefs"),2019:("Michael Thomas","New Orleans Saints"),
 2020:("Derrick Henry","Tennessee Titans"),2021:("Cooper Kupp","Los Angeles Rams"),2022:("Justin Jefferson","Minnesota Vikings"),
 2023:("Christian McCaffrey","San Francisco 49ers"),2024:("Saquon Barkley","Philadelphia Eagles"),2025:("Jaxon Smith-Njigba","Seattle Seahawks")}
_DPOY={1971:("Alan Page","Minnesota Vikings"),1972:("Joe Greene","Pittsburgh Steelers"),1973:("Dick Anderson","Miami Dolphins"),
 1974:("Joe Greene","Pittsburgh Steelers"),1975:("Mel Blount","Pittsburgh Steelers"),1976:("Jack Lambert","Pittsburgh Steelers"),
 1977:("Harvey Martin","Dallas Cowboys"),1978:("Randy Gradishar","Denver Broncos"),1979:("Lee Roy Selmon","Tampa Bay Buccaneers"),
 1980:("Lester Hayes","Oakland Raiders"),1981:("Lawrence Taylor","New York Giants"),1982:("Lawrence Taylor","New York Giants"),
 1983:("Doug Betters","Miami Dolphins"),1984:("Kenny Easley","Seattle Seahawks"),1985:("Mike Singletary","Chicago Bears"),
 1986:("Lawrence Taylor","New York Giants"),1987:("Reggie White","Philadelphia Eagles"),1988:("Mike Singletary","Chicago Bears"),
 1989:("Keith Millard","Minnesota Vikings"),1990:("Bruce Smith","Buffalo Bills"),1991:("Pat Swilling","New Orleans Saints"),
 1992:("Cortez Kennedy","Seattle Seahawks"),1993:("Rod Woodson","Pittsburgh Steelers"),1994:("Deion Sanders","San Francisco 49ers"),
 1995:("Bryce Paup","Buffalo Bills"),1996:("Bruce Smith","Buffalo Bills"),1997:("Dana Stubblefield","San Francisco 49ers"),
 1998:("Reggie White","Green Bay Packers"),1999:("Warren Sapp","Tampa Bay Buccaneers"),2000:("Ray Lewis","Baltimore Ravens"),
 2001:("Michael Strahan","New York Giants"),2002:("Derrick Brooks","Tampa Bay Buccaneers"),2003:("Ray Lewis","Baltimore Ravens"),
 2004:("Ed Reed","Baltimore Ravens"),2005:("Brian Urlacher","Chicago Bears"),2006:("Jason Taylor","Miami Dolphins"),
 2007:("Bob Sanders","Indianapolis Colts"),2008:("James Harrison","Pittsburgh Steelers"),2009:("Charles Woodson","Green Bay Packers"),
 2010:("Troy Polamalu","Pittsburgh Steelers"),2011:("Terrell Suggs","Baltimore Ravens"),2012:("J. J. Watt","Houston Texans"),
 2013:("Luke Kuechly","Carolina Panthers"),2014:("J. J. Watt","Houston Texans"),2015:("J. J. Watt","Houston Texans"),
 2016:("Khalil Mack","Oakland Raiders"),2017:("Aaron Donald","Los Angeles Rams"),2018:("Aaron Donald","Los Angeles Rams"),
 2019:("Stephon Gilmore","New England Patriots"),2020:("Aaron Donald","Los Angeles Rams"),2021:("T. J. Watt","Pittsburgh Steelers"),
 2022:("Nick Bosa","San Francisco 49ers"),2023:("Myles Garrett","Cleveland Browns"),2024:("Patrick Surtain II","Denver Broncos"),
 2025:("Myles Garrett","Cleveland Browns")}
# Novatos de AP: año -> (jugador, equipo) o lista si hubo empate. Fuentes: Wikipedia "AP NFL Rookie of the Year"
# cruzada con Pro-Football-Reference (coinciden año por año). De 1957 a 1966 AP daba un solo "Novato del Año"
# (se muestra así); desde 1967 hay ofensivo y defensivo. 1960: PFR dice que AP no dio premios ese año y
# Wikipedia sí pone ganador -> no cuadran, no se muestra (igual que el MVP).
_ROY={1957:("Jim Brown","Cleveland Browns"),1958:("Jimmy Orr","Pittsburgh Steelers"),1959:("Boyd Dowler","Green Bay Packers"),
 1961:("Mike Ditka","Chicago Bears"),1962:("Ronnie Bull","Chicago Bears"),1963:("Paul Flatley","Minnesota Vikings"),
 1964:("Charley Taylor","Washington"),1965:("Gale Sayers","Chicago Bears"),1966:("Johnny Roland","St. Louis Cardinals")}
_OROY={1967:("Mel Farr","Detroit Lions"),1968:("Earl McCullouch","Detroit Lions"),1969:("Calvin Hill","Dallas Cowboys"),
 1970:("Dennis Shaw","Buffalo Bills"),1971:("John Brockington","Green Bay Packers"),1972:("Franco Harris","Pittsburgh Steelers"),
 1973:("Chuck Foreman","Minnesota Vikings"),1974:("Don Woods","San Diego Chargers"),1975:("Mike Thomas","Washington"),
 1976:("Sammy White","Minnesota Vikings"),1977:("Tony Dorsett","Dallas Cowboys"),1978:("Earl Campbell","Houston Oilers"),
 1979:("Ottis Anderson","St. Louis Cardinals"),1980:("Billy Sims","Detroit Lions"),1981:("George Rogers","New Orleans Saints"),
 1982:("Marcus Allen","Los Angeles Raiders"),1983:("Eric Dickerson","Los Angeles Rams"),1984:("Louis Lipps","Pittsburgh Steelers"),
 1985:("Eddie Brown","Cincinnati Bengals"),1986:("Rueben Mayes","New Orleans Saints"),1987:("Troy Stradford","Miami Dolphins"),
 1988:("John Stephens","New England Patriots"),1989:("Barry Sanders","Detroit Lions"),1990:("Emmitt Smith","Dallas Cowboys"),
 1991:("Leonard Russell","New England Patriots"),1992:("Carl Pickens","Cincinnati Bengals"),1993:("Jerome Bettis","Los Angeles Rams"),
 1994:("Marshall Faulk","Indianapolis Colts"),1995:("Curtis Martin","New England Patriots"),1996:("Eddie George","Houston Oilers"),
 1997:("Warrick Dunn","Tampa Bay Buccaneers"),1998:("Randy Moss","Minnesota Vikings"),1999:("Edgerrin James","Indianapolis Colts"),
 2000:("Mike Anderson","Denver Broncos"),2001:("Anthony Thomas","Chicago Bears"),2002:("Clinton Portis","Denver Broncos"),
 2003:("Anquan Boldin","Arizona Cardinals"),2004:("Ben Roethlisberger","Pittsburgh Steelers"),2005:("Cadillac Williams","Tampa Bay Buccaneers"),
 2006:("Vince Young","Tennessee Titans"),2007:("Adrian Peterson","Minnesota Vikings"),2008:("Matt Ryan","Atlanta Falcons"),
 2009:("Percy Harvin","Minnesota Vikings"),2010:("Sam Bradford","St. Louis Rams"),2011:("Cam Newton","Carolina Panthers"),
 2012:("Robert Griffin III","Washington"),2013:("Eddie Lacy","Green Bay Packers"),2014:("Odell Beckham Jr.","New York Giants"),
 2015:("Todd Gurley","St. Louis Rams"),2016:("Dak Prescott","Dallas Cowboys"),2017:("Alvin Kamara","New Orleans Saints"),
 2018:("Saquon Barkley","New York Giants"),2019:("Kyler Murray","Arizona Cardinals"),2020:("Justin Herbert","Los Angeles Chargers"),
 2021:("Ja'Marr Chase","Cincinnati Bengals"),2022:("Garrett Wilson","New York Jets"),2023:("C. J. Stroud","Houston Texans"),
 2024:("Jayden Daniels","Washington"),2025:("Tetairoa McMillan","Carolina Panthers")}
_DROY={1967:("Lem Barney","Detroit Lions"),1968:("Claude Humphrey","Atlanta Falcons"),1969:("Joe Greene","Pittsburgh Steelers"),
 1970:("Bruce Taylor","San Francisco 49ers"),1971:("Isiah Robertson","Los Angeles Rams"),1972:("Willie Buchanon","Green Bay Packers"),
 1973:("Wally Chambers","Chicago Bears"),1974:("Jack Lambert","Pittsburgh Steelers"),1975:("Robert Brazile","Houston Oilers"),
 1976:("Mike Haynes","New England Patriots"),1977:("A. J. Duhe","Miami Dolphins"),1978:("Al Baker","Detroit Lions"),
 1979:("Jim Haslett","Buffalo Bills"),1980:[("Buddy Curry","Atlanta Falcons"),("Al Richardson","Atlanta Falcons")],
 1981:("Lawrence Taylor","New York Giants"),1982:("Chip Banks","Cleveland Browns"),1983:("Vernon Maxwell","Baltimore Colts"),
 1984:("Bill Maas","Kansas City Chiefs"),1985:("Duane Bickett","Indianapolis Colts"),1986:("Leslie O'Neal","San Diego Chargers"),
 1987:("Shane Conlan","Buffalo Bills"),1988:("Erik McMillan","New York Jets"),1989:("Derrick Thomas","Kansas City Chiefs"),
 1990:("Mark Carrier","Chicago Bears"),1991:("Mike Croel","Denver Broncos"),1992:("Dale Carter","Kansas City Chiefs"),
 1993:("Dana Stubblefield","San Francisco 49ers"),1994:("Tim Bowens","Miami Dolphins"),1995:("Hugh Douglas","New York Jets"),
 1996:("Simeon Rice","Arizona Cardinals"),1997:("Peter Boulware","Baltimore Ravens"),1998:("Charles Woodson","Oakland Raiders"),
 1999:("Jevon Kearse","Tennessee Titans"),2000:("Brian Urlacher","Chicago Bears"),2001:("Kendrell Bell","Pittsburgh Steelers"),
 2002:("Julius Peppers","Carolina Panthers"),2003:("Terrell Suggs","Baltimore Ravens"),2004:("Jonathan Vilma","New York Jets"),
 2005:("Shawne Merriman","San Diego Chargers"),2006:("DeMeco Ryans","Houston Texans"),2007:("Patrick Willis","San Francisco 49ers"),
 2008:("Jerod Mayo","New England Patriots"),2009:("Brian Cushing","Houston Texans"),2010:("Ndamukong Suh","Detroit Lions"),
 2011:("Von Miller","Denver Broncos"),2012:("Luke Kuechly","Carolina Panthers"),2013:("Sheldon Richardson","New York Jets"),
 2014:("Aaron Donald","St. Louis Rams"),2015:("Marcus Peters","Kansas City Chiefs"),2016:("Joey Bosa","San Diego Chargers"),
 2017:("Marshon Lattimore","New Orleans Saints"),2018:("Shaquille Leonard","Indianapolis Colts"),2019:("Nick Bosa","San Francisco 49ers"),
 2020:("Chase Young","Washington"),2021:("Micah Parsons","Dallas Cowboys"),2022:("Sauce Gardner","New York Jets"),
 2023:("Will Anderson Jr.","Houston Texans"),2024:("Jared Verse","Los Angeles Rams"),2025:("Carson Schwesinger","Cleveland Browns")}
# Regreso del Año (AP Comeback Player). Fuentes: Wikipedia "AP NFL Comeback Player of the Year" + PFR + NFL.com (2025).
# AP lo dio en 1963-1966 (aquí solo el ganador de la NFL; el de la AFL no) y desde 1998. PFR pone ganadores en
# 1972-1997 que Wikipedia dice que no eran de AP -> no cuadran, no se muestran. 2005: compartido.
_CPOY={1963:("Jim Martin","Baltimore Colts"),1964:("Lenny Moore","Baltimore Colts"),1965:("John Brodie","San Francisco 49ers"),
 1966:("Dick Bass","Los Angeles Rams"),
 1998:("Doug Flutie","Buffalo Bills"),1999:("Bryant Young","San Francisco 49ers"),2000:("Joe Johnson","New Orleans Saints"),
 2001:("Garrison Hearst","San Francisco 49ers"),2002:("Tommy Maddox","Pittsburgh Steelers"),2003:("Jon Kitna","Cincinnati Bengals"),
 2004:("Drew Brees","San Diego Chargers"),2005:[("Tedy Bruschi","New England Patriots"),("Steve Smith Sr.","Carolina Panthers")],
 2006:("Chad Pennington","New York Jets"),2007:("Greg Ellis","Dallas Cowboys"),2008:("Chad Pennington","Miami Dolphins"),
 2009:("Tom Brady","New England Patriots"),2010:("Michael Vick","Philadelphia Eagles"),2011:("Matthew Stafford","Detroit Lions"),
 2012:("Peyton Manning","Denver Broncos"),2013:("Philip Rivers","San Diego Chargers"),2014:("Rob Gronkowski","New England Patriots"),
 2015:("Eric Berry","Kansas City Chiefs"),2016:("Jordy Nelson","Green Bay Packers"),2017:("Keenan Allen","Los Angeles Chargers"),
 2018:("Andrew Luck","Indianapolis Colts"),2019:("Ryan Tannehill","Tennessee Titans"),2020:("Alex Smith","Washington"),
 2021:("Joe Burrow","Cincinnati Bengals"),2022:("Geno Smith","Seattle Seahawks"),2023:("Joe Flacco","Cleveland Browns"),
 2024:("Joe Burrow","Cincinnati Bengals"),2025:("Christian McCaffrey","San Francisco 49ers")}
# Entrenador del Año (AP). Fuentes: Wikipedia "AP NFL Coach of the Year" + PFR (coinciden; 1960 igual que arriba,
# no se muestra). 1967: compartido.
_COY={1957:("George Wilson","Detroit Lions"),1958:("Weeb Ewbank","Baltimore Colts"),1959:("Vince Lombardi","Green Bay Packers"),
 1961:("Allie Sherman","New York Giants"),1962:("Allie Sherman","New York Giants"),1963:("George Halas","Chicago Bears"),
 1964:("Don Shula","Baltimore Colts"),1965:("George Halas","Chicago Bears"),1966:("Tom Landry","Dallas Cowboys"),
 1967:[("George Allen","Los Angeles Rams"),("Don Shula","Baltimore Colts")],1968:("Don Shula","Baltimore Colts"),
 1969:("Bud Grant","Minnesota Vikings"),1970:("Paul Brown","Cincinnati Bengals"),1971:("George Allen","Washington"),
 1972:("Don Shula","Miami Dolphins"),1973:("Chuck Knox","Los Angeles Rams"),1974:("Don Coryell","St. Louis Cardinals"),
 1975:("Ted Marchibroda","Baltimore Colts"),1976:("Forrest Gregg","Cleveland Browns"),1977:("Red Miller","Denver Broncos"),
 1978:("Jack Patera","Seattle Seahawks"),1979:("Jack Pardee","Washington"),1980:("Chuck Knox","Buffalo Bills"),
 1981:("Bill Walsh","San Francisco 49ers"),1982:("Joe Gibbs","Washington"),1983:("Joe Gibbs","Washington"),
 1984:("Chuck Knox","Seattle Seahawks"),1985:("Mike Ditka","Chicago Bears"),1986:("Bill Parcells","New York Giants"),
 1987:("Jim Mora","New Orleans Saints"),1988:("Mike Ditka","Chicago Bears"),1989:("Lindy Infante","Green Bay Packers"),
 1990:("Jimmy Johnson","Dallas Cowboys"),1991:("Wayne Fontes","Detroit Lions"),1992:("Bill Cowher","Pittsburgh Steelers"),
 1993:("Dan Reeves","New York Giants"),1994:("Bill Parcells","New England Patriots"),1995:("Ray Rhodes","Philadelphia Eagles"),
 1996:("Dom Capers","Carolina Panthers"),1997:("Jim Fassel","New York Giants"),1998:("Dan Reeves","Atlanta Falcons"),
 1999:("Dick Vermeil","St. Louis Rams"),2000:("Jim Haslett","New Orleans Saints"),2001:("Dick Jauron","Chicago Bears"),
 2002:("Andy Reid","Philadelphia Eagles"),2003:("Bill Belichick","New England Patriots"),2004:("Marty Schottenheimer","San Diego Chargers"),
 2005:("Lovie Smith","Chicago Bears"),2006:("Sean Payton","New Orleans Saints"),2007:("Bill Belichick","New England Patriots"),
 2008:("Mike Smith","Atlanta Falcons"),2009:("Marvin Lewis","Cincinnati Bengals"),2010:("Bill Belichick","New England Patriots"),
 2011:("Jim Harbaugh","San Francisco 49ers"),2012:("Bruce Arians","Indianapolis Colts"),2013:("Ron Rivera","Carolina Panthers"),
 2014:("Bruce Arians","Arizona Cardinals"),2015:("Ron Rivera","Carolina Panthers"),2016:("Jason Garrett","Dallas Cowboys"),
 2017:("Sean McVay","Los Angeles Rams"),2018:("Matt Nagy","Chicago Bears"),2019:("John Harbaugh","Baltimore Ravens"),
 2020:("Kevin Stefanski","Cleveland Browns"),2021:("Mike Vrabel","Tennessee Titans"),2022:("Brian Daboll","New York Giants"),
 2023:("Kevin Stefanski","Cleveland Browns"),2024:("Kevin O'Connell","Minnesota Vikings"),2025:("Mike Vrabel","New England Patriots")}
# Premios por temporada en el orden en que se muestran: [etiqueta, jugador, equipo]
# Cada año: agregar una línea en cada diccionario. Si hay empate, poner una lista: 2005:[("A","Eq"),("B","Eq")]
AW_NFL={}
for lbl,dd in [("Jugador Ofensivo del Año",_OPOY),("Jugador Defensivo del Año",_DPOY),("Novato del Año",_ROY),
               ("Novato Ofensivo del Año",_OROY),("Novato Defensivo del Año",_DROY),("Regreso del Año",_CPOY),
               ("Entrenador del Año",_COY)]:
    for y,v in sorted(dd.items()):
        for (p,t) in (v if isinstance(v,list) else [v]): AW_NFL.setdefault(str(y),[]).append([lbl,p,t])

HISTORIA = {"mx": HIST_MX, "nfl": HIST_NFL}
HIST_AW = {"nfl": AW_NFL}  # premios extra por temporada (se muestran debajo del MVP)
out['historia']={k:[{"t":t,"c":c,"s":s,"f":f,"g":[list(x) for x in g],"n":n,"a":HIST_AW.get(k,{}).get(t,[])} for (t,c,s,f,g,n) in v] for k,v in HISTORIA.items()}
# Selección mexicana: palmarés y récords (datos fijos). Fuentes: Wikipedia "Mexico national football
# team" y "... records and statistics" (al 5 jul 2026), cruzado con Récord / Mediotiempo para los goles
# de Raúl Jiménez (48 oficiales FIFA; 49 contando el de Martinica). Actualizar a mano.
SEL_HIST = {
  "al": "5 de julio de 2026",
  "titulos": [  # [competición, [años]] — títulos oficiales (FIFA o confederación)
    ["Copa Oro / Campeonato de Concacaf", [1965, 1971, 1977, 1993, 1996, 1998, 2003, 2009, 2011, 2015, 2019, 2023, 2025]],
    ["Copa Confederaciones", [1999]],
    ["Nations League de Concacaf", [2025]],
    ["Copa Concacaf", [2015]],
    ["Campeonato NAFC", [1947, 1949]],
  ],
  "otros": [  # otros títulos de la selección mayor
    ["Copa de Naciones de Norteamérica", [1991]],
    ["Juegos Centroamericanos y del Caribe", [1935, 1938]],
  ],
  "resultados": [  # mejores resultados sin título
    ["Mundial", "Cuartos de final (1970 y 1986)"],
    ["Copa América", "Subcampeón (1993 y 2001)"],
    ["Juegos Olímpicos (Sub-23)", "Medalla de oro (Londres 2012)"],
  ],
  "goleadores": [  # [jugador, goles, años]
    ["Javier Hernández", 52, "2009–2019"], ["Raúl Jiménez", 48, "2013–"], ["Jared Borgetti", 46, "1997–2008"],
    ["Cuauhtémoc Blanco", 38, "1995–2014"], ["Luis Hernández", 35, "1995–2002"], ["Carlos Hermosillo", 34, "1984–1997"],
    ["Enrique Borja", 31, "1966–1975"],
  ],
  "partidos": [  # [jugador, partidos, años]
    ["Andrés Guardado", 180, "2005–2024"], ["Claudio Suárez", 178, "1992–2006"], ["Guillermo Ochoa", 153, "2005–2026"],
    ["Pável Pardo", 147, "1996–2009"], ["Rafael Márquez", 147, "1997–2018"], ["Gerardo Torrado", 144, "1999–2013"],
    ["Héctor Moreno", 132, "2007–2023"], ["Jorge Campos", 129, "1991–2003"], ["Raúl Jiménez", 128, "2013–"],
    ["Jesús Gallardo", 126, "2016–"],
  ],
  "equipo": [  # [récord, valor]
    ["Mundiales jugados", "18 (desde Uruguay 1930)"],
    ["Mejor lugar en el ranking FIFA", "4º (1998, 2003, 2004 y 2006)"],
    ["Mayor goleada a favor", "México 13–0 Bahamas (Toluca, 1987)"],
    ["Peor derrota", "Inglaterra 8–0 México (Londres, 1961)"],
    ["Primer partido", "México 2–1 Guatemala (Ciudad de México, 1923)"],
    ["Historial contra Estados Unidos", "79 partidos: 38 ganados, 17 empates, 24 perdidos"],
    ["Mundial 2026", "Octavos de final: 4 ganados, 1 perdido (10 goles a favor, 3 en contra)"],
    ["Antonio Carbajal", "Primer jugador en disputar 5 Mundiales seguidos (1950–1966)"],
  ],
}
out['sel_hist']=SEL_HIST

# QB
db=pbp[(pbp.qb_dropback==1)&pbp.passer_player_id.notna()]
qb=db.groupby('passer_player_id').agg(plays=('epa','size'),epa=('epa','mean'),cpoe=('cpoe','mean')).reset_index()
py=ps[ps.position=='QB'].groupby('player_id').agg(yds=('passing_yards','sum'),td=('passing_tds','sum'),int_=('passing_interceptions','sum'),att=('attempts','sum'),cmp=('completions','sum')).reset_index()
qb=nm(qb,'passer_player_id').merge(py,on='player_id',how='left')
qb=qb[(qb.plays>=30)&(qb.pos=='QB')]
qb['ypa']=qb.yds/qb.att
out['qb']=[dict(id=r.player_id,n=r.n,t=r.tm,plays=int(r.plays),epa=round(r.epa,3),cpoe=round(r.cpoe,1) if pd.notna(r.cpoe) else None,yds=int(r.yds),td=int(r.td),int=int(r.int_),ypa=round(r.ypa,1)) for r in qb.itertuples()]
# receivers
rec=ps[ps.position.isin(['WR','TE','RB'])].groupby('player_id').agg(rec=('receptions','sum'),tgt=('targets','sum'),yds=('receiving_yards','sum'),td=('receiving_tds','sum'),yac=('receiving_yards_after_catch','sum'),ts=('target_share','mean')).reset_index()
rec=rec.merge(names,on='player_id'); rec=rec[rec.tgt>=5]
rec['ypr']=rec.yds/rec.rec.replace(0,np.nan)
out['rec']=[dict(id=r.player_id,n=r.n,p=r.pos,t=r.tm,rec=int(r.rec),tgt=int(r.tgt),yds=int(r.yds),td=int(r.td),ypr=round(r.ypr,1) if pd.notna(r.ypr) else 0,ts=round(float(r.ts or 0),3)) for r in rec.itertuples()]
# rushers
ru=pbp[(pbp.rush_attempt==1)&pbp.rusher_player_id.notna()].groupby('rusher_player_id').agg(car=('epa','size'),epa=('epa','mean'),yds=('rushing_yards','sum'),td=('rush_touchdown','sum')).reset_index()
ru=nm(ru,'rusher_player_id'); ru=ru[(ru.car>=10)&(ru.pos.isin(['RB','QB','WR']))]
ru['ypc']=ru.yds/ru.car
out['rush']=[dict(id=r.player_id,n=r.n,p=r.pos,t=r.tm,car=int(r.car),yds=int(r.yds),td=int(r.td),ypc=round(r.ypc,1),epa=round(r.epa,3)) for r in ru.itertuples()]
# teams
g=sch.dropna(subset=['home_score'])
rows=[]
for r in g.itertuples():
    rows.append((r.home_team,r.away_team,r.home_score,r.away_score,r.week)); rows.append((r.away_team,r.home_team,r.away_score,r.home_score,r.week))
gm=pd.DataFrame(rows,columns=['tm','opp','pf','pa','wk'])
gm['w']=(gm.pf>gm.pa).astype(int); gm['l']=(gm.pf<gm.pa).astype(int); gm['tie']=(gm.pf==gm.pa).astype(int)
rec_t=gm.groupby('tm').agg(w=('w','sum'),l=('l','sum'),tie=('tie','sum'),pf=('pf','sum'),pa=('pa','sum')).reset_index()
rec_t['pct']=(rec_t.w+0.5*rec_t.tie)/(rec_t.w+rec_t.l+rec_t.tie)
winners=set(rec_t[rec_t.pct>0.5].tm)
gm['vsw']=gm.opp.isin(winners)
vw=gm[gm.vsw].groupby('tm').agg(vw_w=('w','sum'),vw_l=('l','sum')).reset_index()
off=pbp[pbp.play_type.isin(['pass','run'])].groupby('posteam').agg(off_epa=('epa','mean')).reset_index().rename(columns={'posteam':'tm'})
de=pbp[pbp.play_type.isin(['pass','run'])].groupby('defteam').agg(def_epa=('epa','mean')).reset_index().rename(columns={'defteam':'tm'})
sk=pbp[pbp.sack==1].groupby('defteam').size().rename('sacks').reset_index().rename(columns={'defteam':'tm'})
to=pbp.groupby('defteam').agg(ints=('interception','sum'),fum=('fumble_lost','sum')).reset_index().rename(columns={'defteam':'tm'})
T=rec_t.merge(vw,on='tm',how='left').merge(off,on='tm').merge(de,on='tm').merge(sk,on='tm',how='left').merge(to,on='tm',how='left').fillna(0)
out['teams']=[dict(t=r.tm,w=int(r.w),l=int(r.l),pf=int(r.pf),pa=int(r.pa),vw=f"{int(r.vw_w)}-{int(r.vw_l)}",vwg=int(r.vw_w+r.vw_l),vww=int(r.vw_w),oepa=round(r.off_epa,3),depa=round(r.def_epa,3),sacks=int(r.sacks),tko=int(r.ints+r.fum)) for r in T.itertuples()]
# fantasy: ownership + ECR value for all players via ros ppr pages
rr=rank[rank.page_type.isin(['redraft-qb','redraft-rb','redraft-wr','redraft-te'])]
ov=rank[rank.page_type=='redraft-overall'][['id','ecr']].rename(columns={'ecr':'ecr_ov'})
rr=rr.merge(ov,on='id',how='left')
mp=ids[['fantasypros_id','gsis_id']].dropna().copy(); mp['fantasypros_id']=mp.fantasypros_id.astype(int); mp=mp.drop_duplicates('fantasypros_id')
rr=rr.merge(mp,left_on='id',right_on='fantasypros_id',how='left')
# usage from player stats
u=ps[ps.position.isin(['QB','RB','WR','TE'])]
last=u[u.week==wk].set_index('player_id'); prev=u[u.week==wk-1].set_index('player_id')
sc=nfl.load_snap_counts(S).to_pandas(); mapp=ids[['pfr_id','gsis_id']].dropna()
sc=sc.merge(mapp,left_on='pfr_player_id',right_on='pfr_id').rename(columns={'gsis_id':'player_id'})
snl=sc[sc.week==wk].set_index('player_id').offense_pct; snp=sc[sc.week==wk-1].set_index('player_id').offense_pct
tot=u.groupby('player_id').agg(ppr=('fantasy_points_ppr','sum'),g=('week','nunique'))
fan=[]
for r in rr.drop_duplicates('id').itertuples():
    pid=r.gsis_id
    L=last.loc[pid] if isinstance(pid,str) and pid in last.index else None
    P=prev.loc[pid] if isinstance(pid,str) and pid in prev.index else None
    opp=lambda x: int((x.carries or 0)+(x.targets or 0)) if x is not None else 0
    fan.append(dict(g=pid if isinstance(pid,str) else None,n=r.player,p=r.pos,t=r.team,own=round(float(r.player_owned_avg),1) if pd.notna(r.player_owned_avg) else None,
        ecr=round(float(r.ecr_ov),1) if pd.notna(r.ecr_ov) else None, pr=round(float(r.ecr),1),
        ppg=round(float(tot.loc[pid].ppr/tot.loc[pid].g),1) if isinstance(pid,str) and pid in tot.index else None,
        opp=opp(L), opp0=opp(P),
        snap=round(float(snl.get(pid,np.nan)),2) if isinstance(pid,str) and pd.notna(snl.get(pid,np.nan)) else None,
        snap0=round(float(snp.get(pid,np.nan)),2) if isinstance(pid,str) and pd.notna(snp.get(pid,np.nan)) else None))
out['fantasy']=fan

# ---------- Extras: capturas, Next Gen Stats, drops, tendencias de equipo, defensa, Sleeper ----------
def rnd(v,d=1):
    return None if v is None or pd.isna(v) else round(float(v),d)
tot_p=ps.groupby('player_id').agg(sk=('sacks_suffered','sum'),sky=('sack_yards_lost','sum'))
ngp=nfl.load_nextgen_stats(stat_type='passing').to_pandas()
ngp=ngp[(ngp.season==S)&(ngp.week==0)].drop_duplicates('player_gsis_id').set_index('player_gsis_id')
for q in out['qb']:
    k=int(tot_p.sk.get(q['id'],0)); q['sk']=k; q['skr']=rnd(k/q['plays'],3) if q['plays'] else None
    q['ttt']=rnd(ngp.avg_time_to_throw.get(q['id'],np.nan),2); q['iay']=rnd(ngp.avg_intended_air_yards.get(q['id'],np.nan),1)
ngr=nfl.load_nextgen_stats(stat_type='receiving').to_pandas()
ngr=ngr[(ngr.season==S)&(ngr.week==0)].drop_duplicates('player_gsis_id').set_index('player_gsis_id')
try:
    adv=nfl.load_pfr_advstats(S,stat_type='rec').to_pandas()
    adv=adv.merge(ids[['pfr_id','gsis_id']].dropna(),left_on='pfr_player_id',right_on='pfr_id')
    drops=adv.groupby('gsis_id').receiving_drop.sum()
except Exception:
    drops=pd.Series(dtype=float)
for r in out['rec']:
    r['sep']=rnd(ngr.avg_separation.get(r['id'],np.nan),1)
    r['ays']=rnd(ngr.percent_share_of_intended_air_yards.get(r['id'],np.nan),1)
    r['yacx']=rnd(ngr.avg_yac_above_expectation.get(r['id'],np.nan),1)
    d=drops.get(r['id'],np.nan); r['drop']=None if pd.isna(d) else int(d)
pr=pbp[pbp.play_type.isin(['pass','run'])]
tend=pr.groupby('posteam').agg(pp=('pass_attempt','mean'),proe=('pass_oe','mean')).reset_index()
for t in out['teams']:
    x=tend[tend.posteam==t['t']]
    if len(x):
        t['pp']=rnd(x.pp.iloc[0],3); t['rp']=rnd(1-x.pp.iloc[0],3); t['proe']=rnd(x.proe.iloc[0],1)
DEF=['LB','CB','DT','SAF','DE','DB','OLB','FS','S','MLB','ILB','NT','DL','EDGE']
dfn=ps[ps.position.isin(DEF)].groupby('player_id').agg(n=('player_display_name','last'),p=('position','last'),t=('team','last'),
    solo=('def_tackles_solo','sum'),ast=('def_tackle_assists','sum'),tfl=('def_tackles_for_loss','sum'),sk=('def_sacks','sum'),
    qbh=('def_qb_hits','sum'),int_=('def_interceptions','sum'),pd_=('def_pass_defended','sum'),ff=('def_fumbles_forced','sum'),
    fr=('fumble_recovery_opp','sum'),td=('def_tds','sum')).reset_index()
dfn['tk']=dfn.solo+dfn.ast
dfn=dfn[(dfn.tk>=4)|(dfn.sk>0)|(dfn.int_>0)|(dfn.ff>0)|(dfn.fr>0)]
out['def']=[dict(id=r.player_id,n=r.n,p=r.p,t=r.t,tk=int(r.tk),solo=int(r.solo),tfl=rnd(r.tfl,1),sk=rnd(r.sk,1),qbh=int(r.qbh),int=int(r.int_),pd=int(r.pd_),ff=int(r.ff),fr=int(r.fr),td=int(r.td)) for r in dfn.itertuples()]
sl=ids[ids.sleeper_id.notna()&ids.position.isin(['QB','RB','WR','TE','K'])].copy()
sl['sid']=sl.sleeper_id.astype(int).astype(str)
sl=sl.drop_duplicates('sid')
out['sleeper']={r.sid:[r.name,r.position,r.team if isinstance(r.team,str) else '',r.gsis_id if isinstance(r.gsis_id,str) else ''] for r in sl.itertuples()}
out['season']=int(S)
SL_QB={}
try:
    import urllib.request as _ur
    _req=_ur.Request("https://api.sleeper.app/v1/players/nfl",headers={"User-Agent":"Mozilla/5.0 (La Pizarra)"})
    with _ur.urlopen(_req,timeout=60) as _r: _spl=json.loads(_r.read().decode("utf-8"))
    _n=0
    for _sid,_p in _spl.items():
        if _p.get("position") not in ("QB","RB","WR","TE","K"): continue
        _prev=out['sleeper'].get(_sid)
        _g=(_prev[3] if _prev and _prev[3] else (_p.get("gsis_id") or "").strip())
        out['sleeper'][_sid]=[_p.get("full_name") or f"{_p.get('first_name','')} {_p.get('last_name','')}".strip(),_p.get("position"),_p.get("team") or "",_g]
        _n+=1
    print(f"Sleeper: {_n} jugadores en el mapa")
    # Titulares para el análisis de la Quiniela: orden 1 en la tabla de profundidad de Sleeper
    # (campos depth_chart_order / depth_chart_position). Se imprimen ejemplos para confirmarlo en Actions.
    _TFIX={"LAR":"LA","WSH":"WAS","JAC":"JAX"}
    _st={}
    for _p in _spl.values():
        _t=_p.get("team")
        if not _t or _p.get("depth_chart_order")!=1: continue
        _nm=_p.get("full_name") or f"{_p.get('first_name','')} {_p.get('last_name','')}".strip()
        _st.setdefault(_TFIX.get(_t,_t),[]).append([_nm,_p.get("depth_chart_position") or _p.get("position") or "",_p.get("position") or ""])
    out['starters']=_st
    # QB que va a jugar esta semana según Sleeper (13 nov 2026): el de menor orden en la tabla de profundidad que no esté
    # fuera (Out/IR/Doubtful/PUP/Sus). nflverse a veces trae mal el titular proyectado (puso a Huntley y era Brissett).
    _qq={}
    for _p in _spl.values():
        _t=_p.get("team")
        if not _t or _p.get("position")!="QB" or _p.get("depth_chart_position") not in (None,"QB") or not _p.get("depth_chart_order"): continue
        if (_p.get("injury_status") or "") in ("Out","IR","Doubtful","PUP","Sus","NA"): continue
        _nm=_p.get("full_name") or f"{_p.get('first_name','')} {_p.get('last_name','')}".strip()
        _qq.setdefault(_TFIX.get(_t,_t),[]).append((_p["depth_chart_order"],_nm))
    SL_QB={t:min(v)[1] for t,v in _qq.items()}
    print("QB de Sleeper esta semana:",", ".join(f"{t} {q}" for t,q in sorted(SL_QB.items())[:8]),"…")
    _ej=sorted(_st.items())[:2]
    print(f"Titulares Sleeper: {len(_st)} equipos, {sum(len(v) for v in _st.values())} jugadores; ej.: "+" | ".join(f"{t}: "+", ".join(f"{x[1]} {x[0]}" for x in v[:6]) for t,v in _ej))
except Exception as _ex:
    print("Sleeper: no se pudo descargar la lista de jugadores:",_ex)
heads=ps.groupby('player_id').headshot_url.last()
for lst in ('qb','rec','rush','def'):
    for r in out[lst]:
        h=heads.get(r['id']); r['img']=h if isinstance(h,str) else None
lg=nfl.load_teams().to_pandas().team_league_logo.dropna()
out['nfl_logo']=lg.iloc[0] if len(lg) else None

# ---------- Partidos de la semana (NFL) ----------
from zoneinfo import ZoneInfo
from datetime import datetime
COORD={"ATL97":(33.7554,-84.4008),"BAL00":(39.2780,-76.6227),"BOS00":(42.0909,-71.2643),"BUF00":(42.7738,-78.7870),"CAR00":(35.2258,-80.8528),
"CHI98":(41.8623,-87.6167),"CIN00":(39.0955,-84.5161),"CLE00":(41.5061,-81.6995),"DAL00":(32.7473,-97.0945),"DEN00":(39.7439,-105.0201),
"DET00":(42.3400,-83.0456),"GNB00":(44.5013,-88.0622),"HOU00":(29.6847,-95.4107),"IND00":(39.7601,-86.1639),"JAX00":(30.3239,-81.6373),
"KAN00":(39.0489,-94.4839),"LAX01":(33.9535,-118.3392),"LON00":(51.5560,-0.2796),"LON02":(51.6043,-0.0664),"MAD01":(40.4531,-3.6883),
"MEL00":(-37.8200,144.9834),"MEX00":(19.3029,-99.1505),"MIA00":(25.9580,-80.2389),"MIN01":(44.9737,-93.2575),"MUN01":(48.2188,11.6247),
"NAS00":(36.1665,-86.7713),"NOR00":(29.9511,-90.0812),"NYC01":(40.8135,-74.0745),"PAR00":(48.9245,2.3602),"PHI00":(39.9008,-75.1675),
"PHO00":(33.5276,-112.2626),"PIT00":(40.4468,-80.0158),"RIO00":(-22.9121,-43.2302),"SEA00":(47.5952,-122.3316),"SFO01":(37.4030,-121.9700),
"TAM00":(27.9759,-82.5033),"VEG00":(36.0909,-115.1833),"WAS00":(38.9078,-76.8645)}
BYNAME={"Tottenham Hotspur Stadium":"LON02","Wembley Stadium":"LON00"}
OPEN_AIR={"MUN01","PAR00","MEL00"}  # el dato de techo viene mal para estos estadios
teams=nfl.load_teams().to_pandas().set_index('team_abbr')
full=nfl.load_schedules(S).to_pandas(); full=full[full.game_type=='REG']
pend=full[full.home_score.isna()]
gw=int(pend.week.min()) if len(pend) else int(full.week.max())
ET=ZoneInfo("America/New_York")
def team_info(a):
    if a in teams.index:
        t=teams.loc[a]; return dict(a=a,n=t.team_nick,c=t.team_color,logo=t.team_logo_espn)
    return dict(a=a,n=a,c="#555",logo="")
gl=[]
for r in full[full.week==gw].sort_values(['gameday','gametime']).itertuples():
    try:
        ko=datetime.strptime(f"{r.gameday} {r.gametime}","%Y-%m-%d %H:%M").replace(tzinfo=ET).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ")
    except Exception:
        ko=None
    sid=r.stadium_id if isinstance(r.stadium_id,str) and r.stadium_id else BYNAME.get(r.stadium)
    roof=r.roof if isinstance(r.roof,str) else None
    if sid in OPEN_AIR: roof="outdoors"
    ll=COORD.get(sid)
    gl.append(dict(ko=ko,away=team_info(r.away_team),home=team_info(r.home_team),stadium=r.stadium,roof=roof,
        lat=ll[0] if ll else None,lon=ll[1] if ll else None,
        aml=rnd(r.away_moneyline,0),hml=rnd(r.home_moneyline,0),spread=rnd(r.spread_line,1),total=rnd(r.total_line,1),
        as_=None if pd.isna(r.away_score) else int(r.away_score),hs=None if pd.isna(r.home_score) else int(r.home_score)))
out['games']=gl; out['gweek']=gw

# ---------- NFL: calendario completo, detalle de partidos y power ranking ----------
def _i(v):
    return None if v is None or pd.isna(v) else int(v)
out['nflteams']={a:dict(n=teams.loc[a].team_nick,name=teams.loc[a].team_name,c=teams.loc[a].team_color,logo=teams.loc[a].team_logo_espn) for a in teams.index}
sched=[]
for r in full.sort_values(['week','gameday','gametime']).itertuples():
    tbd=not isinstance(r.gametime,str) or not r.gametime
    try:
        ko=datetime.strptime(f"{r.gameday} {r.gametime if not tbd else '12:00'}","%Y-%m-%d %H:%M").replace(tzinfo=ET).astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ")
    except Exception:
        ko=None
    sid=r.stadium_id if isinstance(r.stadium_id,str) and r.stadium_id else BYNAME.get(r.stadium)
    roof=r.roof if isinstance(r.roof,str) else None
    if sid in OPEN_AIR: roof="outdoors"
    ll=COORD.get(sid)
    sched.append(dict(id=r.game_id,w=int(r.week),ko=ko,tbd=tbd,a=r.away_team,h=r.home_team,st=r.stadium,roof=roof,
        lat=ll[0] if ll else None,lon=ll[1] if ll else None,aml=rnd(r.away_moneyline,0),hml=rnd(r.home_moneyline,0),
        sp=rnd(r.spread_line,1),tot=rnd(r.total_line,1),as_=_i(r.away_score),hs=_i(r.home_score)))
out['sched']=sched

# ---------- Arranca o banca: consenso semanal de expertos (FantasyPros vía ffverse / nflreadpy) ----------
# load_ff_rankings('week'): ranking de consenso de la semana (formato PPR) con calificación de arranque
# (start_sit_grade A+…F), proyección en puntos (r2p_pts), rival y mejor/peor ranking de los expertos.
# Se manda como D.ffw = {w: semana, p: {llave: [lugar en su posición, calificación, proyección, rival, ecr, mejor, peor, nombre, posición, equipo]}}.
# Llave: gsis_id (se cruza con D.sleeper[sid][3]); "DEF:KC" para defensas; "n|nombre|equipo" si no hay gsis.
def _ffw():
    import unicodedata as _ud, re as _re
    w=nfl.load_ff_rankings('week').to_pandas()
    w=w[w.page.isin(['qb','ppr-rb','ppr-wr','ppr-te','k','dst'])].copy()
    if not len(w): return None
    sd=str(w.scrape_date.iloc[0])[:10]
    semanas=[g['w'] for g in sched if g.get('ko') and g['ko'][:10]>=sd]
    if not semanas: return None
    fx={"JAC":"JAX","LAR":"LA","WSH":"WAS"}
    g_of=dict(zip(mp.fantasypros_id,mp.gsis_id))
    def norm(s):
        s=_ud.normalize('NFD',str(s or '')); s=''.join(c for c in s if _ud.category(c)!='Mn').lower()
        s=_re.sub(r'\b(jr|sr|ii|iii|iv|v)\b\.?','',s); return _re.sub(r'[^a-z]','',s)
    P={}
    for r in w.itertuples():
        tm=fx.get(r.team,r.team)
        try: pr=int(''.join(ch for ch in str(r.pos_rank) if ch.isdigit()))
        except Exception: pr=None
        val=[pr,r.start_sit_grade if isinstance(r.start_sit_grade,str) else "",rnd(r.r2p_pts,1),
             r.player_opponent if isinstance(r.player_opponent,str) else "",rnd(r.ecr,1),_i(r.best),_i(r.worst),
             str(r.player_name or ""),str(r.pos or ""),str(tm or "")]   # 28 oct 2026: nombre, posición y equipo (pestaña Rankings)
        if r.pos=='DST': P["DEF:"+str(tm)]=val; continue
        try: g=g_of.get(int(r.fantasypros_id))
        except Exception: g=None
        P[g if isinstance(g,str) else f"n|{norm(r.player_name)}|{tm}"]=val
    return dict(w=min(semanas),fecha=sd,p=P)
try:
    out['ffw']=_ffw()
    print(f"Arranca o banca: semana {out['ffw']['w']}, {len(out['ffw']['p'])} jugadores (consenso del {out['ffw']['fecha']})" if out['ffw'] else "Arranca o banca: sin datos de la semana")
except Exception as ex:
    print("Arranca o banca: no se pudo cargar el consenso semanal:",ex); out['ffw']=None

box={}
done_ids=set(full[full.home_score.notna()].game_id)
pg=pbp[pbp.game_id.isin(done_ids)]
def nm2(x): return x if isinstance(x,str) else "?"
for gid,g in pg.groupby('game_id'):
    home,away=g.home_team.iloc[0],g.away_team.iloc[0]
    # marcador por cuarto
    q={away:[],home:[]}; pa=ph=0
    for qt in sorted(g.qtr.dropna().unique()):
        gg=g[g.qtr==qt]; ea=int(gg.total_away_score.max()); eh=int(gg.total_home_score.max())
        q[away].append(ea-pa); q[home].append(eh-ph); pa,ph=ea,eh
    # jugadas de anotación
    sc=[]
    for r in g[g.sp==1].itertuples():
        score=f"{int(r.total_away_score)}-{int(r.total_home_score)}"
        if (r.extra_point_attempt==1 or r.two_point_attempt==1):
            if sc: sc[-1]['s']=score
            continue
        if r.touchdown==1:
            tm=r.td_team if isinstance(r.td_team,str) else r.posteam
            if r.pass_touchdown==1: txt=f"TD: pase de {nm2(r.passer_player_name)} a {nm2(r.receiver_player_name)}, {int(r.yards_gained or 0)} yds"
            elif r.rush_touchdown==1: txt=f"TD: carrera de {nm2(r.rusher_player_name)}, {int(r.yards_gained or 0)} yds"
            else: txt=f"TD de {nm2(r.td_player_name)} (regreso)"
        elif r.field_goal_result=="made":
            tm=r.posteam; txt=f"Gol de campo de {nm2(r.kicker_player_name)}, {int(r.kick_distance or 0)} yds"
        elif r.safety==1:
            tm=r.defteam; txt="Safety"
        else:
            continue
        sc.append(dict(q=int(r.qtr),t=r.time,tm=tm,x=txt,s=score))
    # estadísticas de equipo
    pr=g[g.play_type.isin(['pass','run'])]
    ts={}
    for tm in (away,home):
        o=pr[pr.posteam==tm]; allp=g[g.posteam==tm]
        ts[tm]=dict(plays=len(o),yds=int(o.yards_gained.sum()),py=int(o[o.pass_attempt==1].yards_gained.sum()),ry=int(o[o.rush_attempt==1].yards_gained.sum()),
            epa=rnd(o.epa.mean(),2),fd=int(allp.first_down.fillna(0).sum()),
            d3=f"{int(allp.third_down_converted.fillna(0).sum())}/{int(allp.third_down_converted.fillna(0).sum()+allp.third_down_failed.fillna(0).sum())}",
            d4=f"{int(allp.fourth_down_converted.fillna(0).sum())}/{int(allp.fourth_down_converted.fillna(0).sum()+allp.fourth_down_failed.fillna(0).sum())}",
            to=int(allp.interception.fillna(0).sum()+allp.fumble_lost.fillna(0).sum()),sk=int(allp.sack.fillna(0).sum()),
            pen=f"{int(((g.penalty==1)&(g.penalty_team==tm)).sum())}-{int(g[(g.penalty==1)&(g.penalty_team==tm)].penalty_yards.fillna(0).sum())}")
    # jugadores
    wk=int(g.week.iloc[0]); pl={}
    for tm in (away,home):
        rows=ps[(ps.week==wk)&(ps.team==tm)]
        L=[]
        for r in rows.itertuples():
            d=dict(n=r.player_display_name,p=r.position)
            if (r.attempts or 0)>0: d['pa']=[int(r.completions),int(r.attempts),int(r.passing_yards or 0),int(r.passing_tds or 0),int(r.passing_interceptions or 0)]
            if (r.carries or 0)>0: d['ru']=[int(r.carries),int(r.rushing_yards or 0),int(r.rushing_tds or 0)]
            if (r.targets or 0)>0: d['re']=[int(r.receptions or 0),int(r.targets),int(r.receiving_yards or 0),int(r.receiving_tds or 0)]
            tk=(r.def_tackles_solo or 0)+(r.def_tackle_assists or 0)
            if tk>0 or (r.def_sacks or 0)>0 or (r.def_interceptions or 0)>0: d['df']=[int(tk),rnd(r.def_sacks,1) or 0,int(r.def_interceptions or 0)]
            f=r.fantasy_points_ppr
            if len(d)>2:
                if f is not None and not pd.isna(f) and ('pa' in d or 'ru' in d or 're' in d): d['ppr']=round(float(f),1)
                L.append(d)
        pl[tm]=L
    box[gid]=dict(q=q,sc=sc,ts=ts,pl=pl)
out['box']=box

# ----- Power ranking NFL -----
def team_metrics(pbp_,sch_,upto):
    p=pbp_[(pbp_.week<=upto)&pbp_.play_type.isin(['pass','run'])]
    off=p.groupby('posteam').epa.mean(); de=p.groupby('defteam').epa.mean()
    g=sch_[(sch_.week<=upto)&sch_.home_score.notna()]
    rows=[]
    for r in g.itertuples():
        rows.append((r.home_team,r.away_team,r.home_score,r.away_score,r.week)); rows.append((r.away_team,r.home_team,r.away_score,r.home_score,r.week))
    gm=pd.DataFrame(rows,columns=['tm','opp','pf','pa','wk'])
    pf=gm.groupby('tm').pf.mean(); pa=gm.groupby('tm').pa.mean()
    # forma: EPA neto en los últimos 3 partidos
    net_g=[]
    for (gid,tm),x in p.groupby(['game_id','posteam']): net_g.append((tm,x.week.iloc[0],x.epa.mean(),'o'))
    for (gid,tm),x in p.groupby(['game_id','defteam']): net_g.append((tm,x.week.iloc[0],-x.epa.mean(),'d'))
    ng=pd.DataFrame(net_g,columns=['tm','wk','v','k']).groupby(['tm','wk']).v.sum().reset_index()
    rec=ng.sort_values('wk').groupby('tm').tail(3).groupby('tm').v.mean()
    return dict(off=off,de=de,pf=pf,pa=pa,rec=rec,gm=gm)
# Peso de la temporada pasada: 70% con 1 partido jugado y baja hasta 0% con 6, POR EQUIPO según sus partidos jugados
# (antes era por número de semana: el partido del jueves cambiaba el peso de los 32 equipos y movía picks ajenos).
PESO_PREV=lambda n:1.0 if n<=0 else max(0.0,0.7*(1-(n-1)/5))
def power_nfl(upto,pbp_=None,sch_=None):
    pbp_=pbp_all if pbp_ is None else pbp_; sch_=full if sch_ is None else sch_
    cur=team_metrics(pbp_,sch_,upto)
    jug=cur['gm'].groupby('tm').size().to_dict()
    prv=team_metrics(pbp_prev,sch_prev,99) if pbp_prev is not None else None
    T=sorted(set(cur['gm'].tm)) if len(cur['gm']) else sorted(set(prv['gm'].tm) if prv else [])
    def bl(k,t):
        c=cur[k].get(t,np.nan) if len(cur['gm']) else np.nan
        if prv is None: return c
        pv=prv[k].get(t,np.nan); w=PESO_PREV(jug.get(t,0))
        if pd.isna(c): return pv
        if pd.isna(pv) or w<=0: return c
        return w*pv+(1-w)*c
    M=pd.DataFrame([dict(t=t,off=bl('off',t),de=bl('de',t),pf=bl('pf',t),pa=bl('pa',t),rec=bl('rec',t)) for t in T]).set_index('t')
    net=M.off-M.de
    sos=cur['gm'].groupby('tm').opp.apply(lambda o: np.nanmean([net.get(x,np.nan) for x in o])) if len(cur['gm']) else pd.Series(0.0,index=M.index)
    M['sos']=sos
    z=lambda s:(s-s.mean())/(s.std(ddof=0) or 1)
    M['score']=0.225*z(M.off)+0.225*z(-M.de)+0.20*z(M.sos)+0.15*z(M.rec)+0.10*z(M.pf)+0.10*z(-M.pa)
    M=M.sort_values('score',ascending=False)
    M['rank']=range(1,len(M)+1)
    wprev=float(np.median([PESO_PREV(jug.get(t,0)) for t in M.index])) if prv is not None and len(M) else 0.0
    return M,wprev
pbp_all=pbp
try:
    pbp_prev=nfl.load_pbp(S-1).to_pandas(); pbp_prev=pbp_prev[pbp_prev.season_type=="REG"]
    sch_prev=nfl.load_schedules(S-1).to_pandas(); sch_prev=sch_prev[sch_prev.game_type=="REG"]
except Exception as ex:
    print("Power ranking: sin temporada pasada:",ex); pbp_prev=None; sch_prev=None
M,wprev=power_nfl(wk)
prevM=power_nfl(wk-1)[0] if wk>1 else None
aqui=os.path.dirname(os.path.abspath(__file__))
try: RJ=json.load(open(os.path.join(aqui,'ranking.json'),encoding='utf-8'))
except Exception: RJ={}
out['ranking_mx']=RJ.get('ligamx',{})
# Ajustes del power ranking de fútbol, una sección por liga (la página escoge la de la liga activa)
out['ranking_fut']={k:RJ.get(k,{}) for k in ['ligamx','premier','laliga','seriea','bundesliga','ligue1']}
out['mx_jfix']=RJ.get('jornadas_mx',[])  # correcciones manuales de jornada para partidos aplazados que se confunden con la Liguilla

order=list(M.index)
for a in RJ.get('nfl',{}).get('ajustes',[]):
    t=a.get('equipo'); mv=int(a.get('mover',0) or 0)
    if t in order and mv:
        i=order.index(t); order.pop(i); order.insert(max(0,min(len(order),i-mv)),t)
com={a.get('equipo'):a.get('comentario','') for a in RJ.get('nfl',{}).get('ajustes',[])}
recs=rec_t.set_index('tm')
smin,smax=M.score.min(),M.score.max()
out['pr_nfl']=[dict(r=i+1,t=t,prev=int(prevM.loc[t,'rank']) if prevM is not None and t in prevM.index else None,
    sc=round(float((M.loc[t,'score']-smin)/((smax-smin) or 1)*100),1),w=int(recs.loc[t,'w']) if t in recs.index else 0,l=int(recs.loc[t,'l']) if t in recs.index else 0,
    off=rnd(M.loc[t,'off'],3),de=rnd(M.loc[t,'de'],3),pf=rnd(M.loc[t,'pf'],1),pa=rnd(M.loc[t,'pa'],1),sos=rnd(M.loc[t,'sos'],3),rec=rnd(M.loc[t,'rec'],3),c=com.get(t,'')) for i,t in enumerate(order)]
out['pr_wprev']=round(wprev*100)
print(f"Power ranking NFL: semana {wk}, peso temporada pasada {round(wprev*100)}% (mediana; cada equipo según sus partidos)")

# ----- Quiniela NFL: modelo de línea propia + líneas de ESPN Pick'em -----
# Margen esperado del local = k × (EPA neto local − EPA neto visita) + hfa. El EPA neto es el mismo del power
# ranking (ofensiva − defensiva, mezclado con la temporada pasada). k y hfa se calibran cada corrida con las
# líneas de cierre de la temporada pasada (qué tanto mueve el mercado la línea por cada punto de EPA neto).
qk,qh=23.0,1.5   # respaldo (calibración 2024-2025: k≈22-24, local≈1.5)
try:
    if pbp_prev is not None:
        _pm=team_metrics(pbp_prev,sch_prev,99); _net=_pm['off']-_pm['de']
        _s=sch_prev[sch_prev.spread_line.notna()]
        _x=(_s.home_team.map(_net)-_s.away_team.map(_net)).astype(float); _ok=_x.notna()
        if _ok.sum()>100:
            _k,_b=np.polyfit(_x[_ok],_s.spread_line[_ok].astype(float),1)
            if 10<_k<45 and -1<_b<4: qk,qh=float(_k),float(_b)
except Exception as ex:
    print("Quiniela: calibración con respaldo:",ex)
out['qmodel']=dict(k=round(qk,2),hfa=round(qh,2),net={t:rnd(M.loc[t,'off']-M.loc[t,'de'],4) for t in M.index})
print(f"Quiniela: modelo k={qk:.1f}, ventaja de local={qh:.1f} pts")
# Duelos previos (análisis de la Quiniela y previa de Partidos): últimos 5 partidos entre cada pareja que falta
# por jugarse esta temporada (desde 1999, temporada regular y playoffs). Equipos que se mudaron, con su abreviatura de hoy.
try:
    _hs=nfl.load_schedules(True).to_pandas()
    for _c in ("home_team","away_team"): _hs[_c]=_hs[_c].replace({"OAK":"LV","SD":"LAC","STL":"LA"})
    _hs=_hs[_hs.home_score.notna()].sort_values("gameday")
    _pairs={tuple(sorted((r.away_team,r.home_team))) for r in full[full.week>=gw].itertuples()}
    _h2h={}
    for _a,_b in _pairs:
        _m=_hs[((_hs.home_team==_a)&(_hs.away_team==_b))|((_hs.home_team==_b)&(_hs.away_team==_a))].tail(5)
        _h2h[f"{_a}|{_b}"]=[dict(s=int(r.season),w=int(r.week),gt=r.game_type,a=r.away_team,h=r.home_team,as_=int(r.away_score),hs=int(r.home_score),sp=rnd(r.spread_line,1)) for r in _m[::-1].itertuples()]
    out['h2h']=_h2h
    print(f"Quiniela: duelos previos de {len(_h2h)} parejas")
except Exception as ex:
    print("Quiniela: no se pudieron armar los duelos previos:",ex)
# Líneas de la quiniela de ESPN (NFL Pick'em). La página las pide directo al navegador; esto es solo respaldo
# por si el navegador no puede (si ESPN también bloquea a GitHub, aquí no sale nada y no pasa nada).
try:
    import urllib.request as _ur
    _rq=_ur.Request("https://gambit-api.fantasy.espn.com/apis/v1/challenges/pigskinpickem",headers={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Version/17.0 Safari/605.1.15","Accept":"application/json"})
    with _ur.urlopen(_rq,timeout=20) as _r: _pk=json.loads(_r.read().decode("utf-8"))
    _keep=lambda o:{k:o.get(k) for k in ("abbrev","subType","additionalInfo","choiceCounters")}|{"mappings":[m for m in o.get("mappings",[]) if m.get("type")=="BETTING_LINE"]}
    out['pickem']=dict(currentScoringPeriod=_pk.get("currentScoringPeriod"),propositions=[{k:p.get(k) for k in ("name","date","lockDate","status","spread")}|{"possibleOutcomes":[_keep(o) for o in p.get("possibleOutcomes",[])]} for p in _pk.get("propositions",[])])
    print(f"Quiniela: ESPN Pick'em {_pk.get('currentScoringPeriod',{}).get('label')} con {len(out['pickem']['propositions'])} partidos")
except Exception as ex:
    print("Quiniela: ESPN Pick'em no respondió desde GitHub (la página lo intenta desde el navegador):",ex)

# ----- Línea propia de la Quiniela (6 oct 2026) -----
# La bitácora de líneas (semana 5 de 2026) mostró que ESPN Pick'em toma la línea de consenso de nflverse el día que
# publica la semana y, si es número entero, le quita medio punto (7 → 6.5, −3 → −2.5) para que no haya empates:
# coincidió en 15 de 15 partidos. Desde LQ_DESDE la Quiniela y los grupos usan esa misma regla con la línea de
# nflverse CONGELADA la primera vez que se ve después de que termina la semana anterior (normalmente el martes en la
# mañana). Cada partido se congela una sola vez (docs/datos/lineas_quiniela.json) y ya no cambia. Antes de LQ_DESDE se
# sigue usando ESPN Pick'em como siempre.
LQ_DESDE={2026:7}
def _lq_regla(sp):
    v=-float(sp)                                      # L = ventaja del local (negativo = el local es favorito)
    if v==int(v): v=(v-0.5) if v>0 else (v+0.5) if v<0 else -0.5   # entero: medio punto hacia cero; "pick": local por medio punto
    return v
# 19 oct 2026: con la bitácora de las semanas 5 y 6 (29 partidos) la línea de DraftKings con la misma regla de medio punto
# coincidió con ESPN en 26 (FanDuel 22, mediana de casas 21, nflverse 22; nflverse además traía NO@NYG con el favorito al revés).
# Por eso la línea propia sale de The Odds API (secreto ODDS_API_KEY; 1 crédito por semana): DraftKings → FanDuel →
# mediana de las casas → nflverse si The Odds API no contesta.
def _lq_regla_L(v):                                   # v ya en convención L (ventaja del local)
    v=math.floor(v*2+0.5)/2 if v>=0 else -math.floor(-v*2+0.5)/2
    if v==int(v): v=(v-0.5) if v>0 else (v+0.5) if v<0 else -0.5
    return v
def _lq_casas():
    clave=os.environ.get("ODDS_API_KEY","").strip()
    if not clave: print("Línea propia: falta ODDS_API_KEY; se usa nflverse"); return {}
    try:
        import urllib.request as _ur
        import sys as _sys; _sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
        from bitacora_lineas import NOMBRES as _NOM
        with _ur.urlopen(f"https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds?regions=us&markets=spreads&oddsFormat=american&apiKey={clave}",timeout=25) as r:
            d=json.loads(r.read().decode("utf-8")); rest=r.headers.get("x-requests-remaining")
        R={}
        for ev in d:
            a=_NOM.get(ev.get("away_team")); h=_NOM.get(ev.get("home_team"))
            if not a or not h: continue
            C={}
            for b in ev.get("bookmakers",[]):
                for m in b.get("markets",[]):
                    if m.get("key")!="spreads": continue
                    pt=next((o.get("point") for o in m.get("outcomes",[]) if o.get("name")==ev.get("home_team")),None)
                    if pt is not None: C[b.get("key")]=float(pt)
            if C: R[f"{a}@{h}"]=C
        print(f"Línea propia: líneas de {len(R)} partidos de The Odds API (quedan {rest} créditos)"); return R
    except Exception as ex:
        print("Línea propia: The Odds API no respondió; se usa nflverse:",ex); return {}
LQ=None
try:
    from datetime import timedelta
    _lqf=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos','lineas_quiniela.json')
    try: _LQ=json.load(open(_lqf,encoding='utf-8'))
    except Exception: _LQ={}
    _ahora=datetime.now(ZoneInfo("UTC"))
    _ko=lambda g:datetime.strptime(g['ko'],"%Y-%m-%dT%H:%MZ").replace(tzinfo=ZoneInfo("UTC")) if g.get('ko') else None
    _pend=[g for g in sched if g.get('hs') is None and g.get('ko') and _ko(g)>_ahora]
    if _pend:
        W=min(g['w'] for g in _pend)
        _ant=[g for g in sched if g['w']==W-1]
        _ant_fin=all(g.get('hs') is not None or (g.get('ko') and _ko(g)<_ahora-timedelta(hours=6)) for g in _ant)
        T=_LQ.setdefault(str(S),{}).setdefault(str(W),{})
        if _ant_fin:
            _falta=[g for g in sched if g['w']==W and f"{g['a']}@{g['h']}" not in T and not g.get('tbd') and not (_ko(g) and _ko(g)<=_ahora)]
            _casas=_lq_casas() if _falta else {}
            for g in _falta:
                k=f"{g['a']}@{g['h']}"; C=_casas.get(k) or {}
                fuente=next((c for c in ("draftkings","fanduel") if C.get(c) is not None),None)
                if fuente: v=C[fuente]
                elif C: v=statistics.median(C.values()); fuente="mediana"
                elif g.get('sp') is not None: v=-float(g['sp']); fuente="nflverse"
                else: continue
                T[k]=dict(L=_lq_regla_L(v),sp=g.get('sp'),casa=v,f=fuente,t=_ahora.strftime("%Y-%m-%dT%H:%MZ"))
        os.makedirs(os.path.dirname(_lqf),exist_ok=True)
        json.dump(_LQ,open(_lqf,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
        if W>=LQ_DESDE.get(S,99) and T:
            LQ=dict(w=W,g={k:v['L'] for k,v in T.items()})
            out['lq']=LQ
        print(f"Línea propia de la Quiniela: semana {W}, {len(T)} partidos congelados"+("" if _ant_fin else " (todavía no termina la semana anterior; se congela después)")+(" — EN USO" if LQ else (" — todavía no hay líneas de nflverse para esta semana" if W>=LQ_DESDE.get(S,99) else f" — se usará desde la semana {LQ_DESDE.get(S,'?')}")))
except Exception as ex:
    print("Línea propia de la Quiniela: no se pudo calcular:",ex)

# ----- Picks de La Pizarra: lo que se muestra en la Quiniela y su récord (con y sin spread) -----
# Cada corrida calcula el pick de La Pizarra de los partidos que NO han empezado, con la misma línea oficial de los
# grupos (ESPN Pick'em de la semana; si no, la de nflverse) y el modelo de hoy. Lo que ya empezó queda congelado.
# Semanas pasadas que no estaban guardadas se calculan una sola vez con los datos que había la mañana de cada partido
# (sin ver el futuro) y con la línea de cierre de nflverse (marcadas "c"). Se guarda en docs/datos/picks_pizarra.json y viaja a la
# página como D.lpz = {semana: {"VIS@LOC": {t: pick con spread, L: ventaja del local, su: pick sin spread, m: nuestra línea, c: 1 si es de cierre}}}.
import math, statistics
def _hungaro(C):   # asignación de costo mínimo (renglones ≤ columnas): devuelve la columna de cada renglón
    n=len(C); m=len(C[0]); INF=float('inf')
    u=[0.0]*(n+1); v=[0.0]*(m+1); p=[0]*(m+1); way=[0]*(m+1)
    for i in range(1,n+1):
        p[0]=i; j0=0; minv=[INF]*(m+1); used=[False]*(m+1)
        while True:
            used[j0]=True; i0=p[j0]; delta=INF; j1=0
            for j in range(1,m+1):
                if not used[j]:
                    cur=C[i0-1][j-1]-u[i0]-v[j]
                    if cur<minv[j]: minv[j]=cur; way[j]=j0
                    if minv[j]<delta: delta=minv[j]; j1=j
            for j in range(m+1):
                if used[j]: u[p[j]]+=delta; v[j]-=delta
                else: minv[j]-=delta
            j0=j1
            if p[j0]==0: break
        while True:
            j1=way[j0]; p[j0]=p[j1]; j0=j1
            if j0==0: break
    r=[None]*n
    for j in range(1,m+1):
        if p[j]: r[p[j]-1]=j-1
    return r
# Semana 4 de 2026 tal como se mostró en la página (antes de la regla del jueves): 14-1 contra el spread.
# Líneas de ESPN Pick'em de esa semana. Solo se usa si el archivo de picks no tiene esa semana.
LPZ_SEMILLA={"2026":{"4":{"PIT@CLE":{"su":"PIT","m":1.5,"t":"CLE","L":2.5},"IND@WAS":{"su":"IND","m":3.2,"t":"WAS","L":3.5},"TEN@BAL":{"su":"BAL","m":8.1,"t":"TEN","L":-11.5},"NE@BUF":{"su":"BUF","m":5.5,"t":"NE","L":-7.5},"NYJ@CHI":{"su":"CHI","m":5.5,"t":"CHI","L":-3.5},"JAX@CIN":{"su":"JAX","m":-2.6,"t":"JAX","L":-2.5},"DAL@HOU":{"su":"HOU","m":1.6,"t":"DAL","L":-2.5},"ARI@NYG":{"su":"ARI","m":0.5,"t":"NYG","L":1.5},"LA@PHI":{"su":"LA","m":-2.7,"t":"LA","L":2.5},"GB@TB":{"su":"GB","m":2.2,"t":"TB","L":3.5},"MIA@MIN":{"su":"MIN","m":8.2,"t":"MIA","L":-11.5},"KC@LV":{"su":"KC","m":-2.3,"t":"LV","L":4.5},"LAC@SEA":{"su":"SEA","m":9.3,"t":"SEA","L":-6.5},"DEN@SF":{"su":"SF","m":8.8,"t":"SF","L":-2.5},"DET@CAR":{"su":"DET","m":1.7,"t":"CAR","L":3.5},"ATL@NO":{"su":"NO","m":2.2,"t":"ATL","L":-2.5}}}}
def _lpz():
    ruta=os.path.join(aqui,'docs','datos','picks_pizarra.json')
    try: H=json.load(open(ruta,encoding='utf-8'))
    except Exception: H={}
    T=H.setdefault(str(S),{})
    ahora=datetime.now(ZoneInfo("UTC")); k,hf=out['qmodel']['k'],out['qmodel']['hfa']; hoy=out['qmodel']['net']
    fx={"WSH":"WAS","LAR":"LA"}; esp={}
    pk=out.get('pickem') or {}; pw=(pk.get('currentScoringPeriod') or {}).get('id')
    for p in pk.get('propositions',[]) if pw else []:
        O=p.get('possibleOutcomes') or []
        A=next((o for o in O if o.get('subType')=='AWAY'),None); Hh=next((o for o in O if o.get('subType')=='HOME'),None)
        if A and Hh and p.get('spread') is not None: esp[f"{fx.get(A['abbrev'],A['abbrev'])}@{fx.get(Hh['abbrev'],Hh['abbrev'])}"]=float(p['spread'])
    if LQ: esp=dict(LQ['g']); pw=LQ['w']               # línea propia (desde LQ_DESDE): reemplaza a ESPN Pick'em
    semq=int(pw or out.get('gweek') or wk+1)          # semana de la quiniela
    # La Pizarra empezó a dar picks en la semana 4 de 2026: antes no hay récord (no se inventan picks que no se hicieron).
    desde=4 if S==2026 else 1
    for w_ in [w_ for w_ in T if int(w_)<desde]: del T[w_]
    # Para semanas pasadas, si los grupos ya tenían su línea oficial en Firebase (partidos_semana), se usa esa
    # (es la de ESPN Pick'em que se vio en la página); si no, la de cierre de nflverse.
    ofi={}
    def oficial(w):
        if w not in ofi:
            ofi[w]={}
            sa=os.environ.get('FIREBASE_SA','').strip()
            if sa:
                try:
                    import firebase_admin
                    from firebase_admin import credentials, firestore
                    if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
                    d=firestore.client().collection('partidos_semana').document(f"{S}-{w}").get().to_dict() or {}
                    ofi[w]={k_:v.get('L') for k_,v in (d.get('games') or {}).items() if v.get('L') is not None}
                except Exception as ex_: print("Picks de La Pizarra: no se leyó la línea oficial de la semana",w,ex_)
        return ofi[w]
    # EPA neto tal como lo veía la página la mañana de un día: solo partidos jugados ANTES de ese día.
    nets={}
    def net_dia(d):
        if d not in nets:
            jug=full[full.gameday<d]; pp=pbp_all[pbp_all.game_id.isin(set(jug.game_id))]
            M_,_=power_nfl(int(pp.week.max()) if len(pp) else 0,pp,jug); nets[d]=(M_.off-M_.de).dropna().to_dict()
        return nets[d]
    phi=lambda x:0.5*(1+math.erf(x/math.sqrt(2)))
    imp=lambda m:None if m is None else (-m/(-m+100) if m<0 else 100/(m+100))
    # Regla (pedida por Santiago el 5 oct 2026): los picks, nuestra línea y la línea de cada partido se actualizan cada
    # mañana hasta el día del PRIMER partido de la semana (normalmente el jueves); la corrida de esa mañana es la final.
    # Después ya no cambian, aunque se juegue el partido del jueves o se mueva la línea.
    dia=dict(zip(full.game_id,full.gameday))
    for w_,G_ in LPZ_SEMILLA.get(str(S),{}).items():      # semanas que ya se jugaron antes de esta regla
        if w_ not in T: T[w_]=json.loads(json.dumps(G_))
    # Regla de picks con spread v2 (13 nov 2026, desde la semana 11 de 2026). Backtest 2015-2026 (2,390 partidos, sin ver el
    # futuro): la regla vieja (nuestra línea vs. la línea) daba 49% y metía de más al local: el mercado ya cobra la ventaja
    # de local (el local cubre 48.9% desde 2010). La nueva: (1) no le suma la ventaja de local a la comparación y (2) va
    # contra el equipo que cubrió por mucho la semana pasada (el mercado sobrerreacciona). 50.2% en 2015-22 y 51.1% en
    # 2023-26; con los picks reales de 2026 habría ido 50-39 en vez de 42-47. Nadie le gana al spread por mucho: es ~51%.
    # La línea propia (m) y el pick sin spread no cambian. Las semanas ya fijas tampoco.
    # v3 (13 nov 2026, mismo día; sustituye a la v2 antes de que se usara): además (3) si un equipo NO trae a su QB titular
    # (el que más partidos ha iniciado esta temporada; nflverse pone el titular proyectado de la semana), se ignora nuestra
    # línea en ese partido porque no sabe de lesiones (ahí la línea de EPA atinaba 47.7%), y (4) 2 puntos a la visita que
    # llega con 3+ días más de descanso (cubre 55% desde 2015, 9 de 12 años). 51.0% en 2015-22 y 52.0% en 2023-26.
    # Se probaron y NO entraron: rachas de victorias (49%), horario estelar (50%), perro divisional y racha cubriendo
    # (mejoran 2023-26 pero no 2015-22), costa oeste a la 1 pm (50%).
    LPZ_V2=11 if S==2026 else 1
    QBR={}; CAN={}
    # Clima (13 nov 2026): pronóstico de Open-Meteo (gratis, sin llave) a la hora del partido en estadios al aire libre.
    # Contra el spread NO mueve el pick (backtest 2010-26: el viento no da ventaja consistente al perro), pero se muestra en
    # el análisis porque con viento de 25+ km/h el under pegó 55%: partido de pocos puntos.
    EST={'BAL':(39.278,-76.623),'BUF':(42.774,-78.787),'CAR':(35.226,-80.853),'CHI':(41.862,-87.617),'CIN':(39.096,-84.516),
         'CLE':(41.506,-81.700),'DEN':(39.744,-105.020),'GB':(44.501,-88.062),'JAX':(30.324,-81.637),'KC':(39.049,-94.484),
         'MIA':(25.958,-80.239),'NE':(42.091,-71.264),'NYG':(40.814,-74.075),'NYJ':(40.814,-74.075),'PHI':(39.901,-75.168),
         'PIT':(40.447,-80.016),'SEA':(47.595,-122.332),'SF':(37.403,-121.970),'TB':(27.976,-82.503),'TEN':(36.167,-86.771),'WAS':(38.908,-76.865)}
    NEUTRAL={'Estadio Banorte':(19.303,-99.150),'Estadio Azteca':(19.303,-99.150),'Wembley Stadium':(51.556,-0.280),'Tottenham Hotspur Stadium':(51.604,-0.066),
             'Allianz Arena':(48.219,11.625),'Olympiastadion Berlin':(52.515,13.239),'Santiago Bernabéu':(40.453,-3.688),'Estadio Santiago Bernabéu':(40.453,-3.688),'Maracanã':(-22.912,-43.230),'Neo Química Arena':(-23.545,-46.474)}
    TECHO={'ARI','ATL','DAL','HOU','IND','DET','LA','LAC','LV','MIN','NO'}
    CLC={}
    # Dos fuentes: Open-Meteo y, si no responde (17 nov: desde GitHub se quedaba en el saludo SSL), el Servicio
    # Meteorológico de EE.UU. (api.weather.gov, gratis, sin llave; todos los estadios al aire libre están en EE.UU.).
    CLC_OM={}
    import re as _re
    from datetime import timezone as _tz, timedelta as _td
    def _get(u,t=8):
        return json.load(urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"lapizarra.mx (avisos@lapizarra.mx)","Accept":"application/geo+json,application/json"}),timeout=t))
    def _clima_om(la,lo,k0):
        d0=k0.strftime("%Y-%m-%d")
        J=_get(f"https://api.open-meteo.com/v1/forecast?latitude={la}&longitude={lo}&hourly=temperature_2m,wind_speed_10m,precipitation_probability,snowfall"
               f"&wind_speed_unit=kmh&timezone=UTC&start_date={d0}&end_date={d0}")['hourly']
        i_=min(range(len(J['time'])),key=lambda i:abs(int(J['time'][i][11:13])-k0.hour)); i2=min(i_+3,len(J['time'])-1)
        return dict(t=round(J['temperature_2m'][i_]),v=round(max(J['wind_speed_10m'][i_:i2+1])),
                    ll=max((J.get('precipitation_probability') or [0])[i_:i2+1] or [0]) or 0,nv=1 if sum(J.get('snowfall',[0])[i_:i2+1] or [0])>0.2 else 0)
    NWS={}
    def _clima_nws(la,lo,k0):
        if (la,lo) not in NWS: NWS[(la,lo)]=_get(f"https://api.weather.gov/points/{la},{lo}",12)['properties']['forecastHourly']
        Pp=_get(NWS[(la,lo)],15)['properties']['periods']
        ini=lambda p_:datetime.fromisoformat(p_['startTime']).astimezone(_tz.utc).replace(tzinfo=None)
        V=[p_ for p_ in Pp if k0-_td(minutes=30)<=ini(p_)<k0+_td(hours=3)]
        if not V: return None
        f2c=lambda f:round((f-32)*5/9); mph=lambda w:max([int(x) for x in _re.findall(r"\d+",w or "")] or [0])
        tF=V[0]['temperature'] if V[0].get('temperatureUnit','F')=='F' else V[0]['temperature']*9/5+32
        return dict(t=f2c(tF),v=round(max(mph(p_.get('windSpeed')) for p_ in V)*1.609),
                    ll=max(((p_.get('probabilityOfPrecipitation') or {}).get('value') or 0) for p_ in V),
                    nv=1 if any('snow' in (p_.get('shortForecast') or '').lower() for p_ in V) else 0)
    def clima(key,g):
        h_=g['h']; roof,loc,est_=CAN.get(key,(None,None,None))
        if loc=='Neutral':      # partidos fuera de EE.UU.: solo los estadios que conocemos (al aire libre)
            if est_ not in NEUTRAL or not g.get('ko'): return None
            la,lo=NEUTRAL[est_]
        else:
            if h_ in TECHO or roof in ('dome','closed'): return {'techo':1}
            if h_ not in EST or not g.get('ko'): return None
            la,lo=EST[h_]
        k0=datetime.strptime(g['ko'],"%Y-%m-%dT%H:%MZ")
        if (k0-datetime.utcnow()).days>14: return None
        if key not in CLC:
            CLC[key]=None
            if not CLC_OM.get('mal'):
                try: CLC[key]=_clima_om(la,lo,k0)
                except Exception as ex_: print("Clima (Open-Meteo):",key,str(ex_)[:120]); CLC_OM['mal']=1   # si falla una vez, ya no se intenta en esta corrida
            if CLC[key] is None:
                try: CLC[key]=_clima_nws(la,lo,k0)
                except Exception as ex_: print("Clima (NWS):",key,str(ex_)[:120])
        return CLC[key]
    try:
        for r_ in full.itertuples():
            QBR[f"{r_.away_team}@{r_.home_team}"]=(r_.week,r_.home_qb_name,r_.away_qb_name,r_.home_rest,r_.away_rest)
            CAN[f"{r_.away_team}@{r_.home_team}"]=(getattr(r_,'roof',None),getattr(r_,'location',None),getattr(r_,'stadium',None))
    except Exception as ex_: print("Picks de La Pizarra: sin QB/descanso de nflverse:",ex_)
    def qb_tit(w):
        cnt={}
        for k_,(w_,hq,aq,_,_) in QBR.items():
            if w_>=w: continue
            hh,aa=k_.split('@')[1],k_.split('@')[0]
            for t_,q_ in ((hh,hq),(aa,aq)):
                if q_ and isinstance(q_,str): cnt.setdefault(t_,{}); cnt[t_][q_]=cnt[t_].get(q_,0)+1
        return {t_:max(c_,key=c_.get) for t_,c_ in cnt.items()}
    # QB que no es el titular (13 nov 2026, v3.1): nuestra línea APRENDE cuánto vale el cambio. Calidad de cada QB = EPA por
    # jugada de pase (dropback) en esta temporada y la pasada, jalada hacia el nivel de un suplente (−0.12) con 250 jugadas
    # de peso (así un novato sin jugadas cuenta como suplente). Backtest 2015-22: cada 0.1 de EPA/jugada de diferencia
    # vale 1.83 puntos de margen (2023-26 lo confirmó: 2.7). Con el ajuste, nuestra línea atina 66.1% de ganadores en
    # esos partidos (sin ajuste 63.4%). Va a la línea, al pick sin spread y al survivor. Contra el spread, en esos partidos
    # el pick se decide por las demás señales: aun ajustada, nuestra línea ahí atinó 48.9% y sin ella 50.5%.
    QB_PTS,QB_PRIOR,QB_K=18.3,-0.12,250
    _abq=lambda n:None if not isinstance(n,str) or not n.strip() else (n.split()[0][0]+"."+" ".join(n.split()[1:])).replace(" Jr.","").replace(" Sr.","").replace(" III","").replace(" II","")
    def _qbdf(pp):
        try:
            x_=pp[(pp.qb_dropback==1)&pp.epa.notna()][['week','passer_player_name','rusher_player_name','epa']].copy()
            x_['q']=x_.passer_player_name.fillna(x_.rusher_player_name); return x_
        except Exception as ex_: print("QB: sin datos de pase:",ex_); return None
    QBP_C=_qbdf(pbp_all); QBP_P=_qbdf(pbp_prev) if pbp_prev is not None else None
    QBC={}
    def qb_cal(nom,w):
        n_=_abq(nom)
        if n_ is None: return QB_PRIOR
        if (n_,w) not in QBC:
            S_=0.0; N_=0
            for X_,todo in ((QBP_C,False),(QBP_P,True)):
                if X_ is None: continue
                y_=X_[(X_.q==n_)&(True if todo else X_.week<w)]; S_+=float(y_.epa.sum()); N_+=len(y_)
            QBC[(n_,w)]=(S_+QB_PRIOR*QB_K)/(N_+QB_K)
        return QBC[(n_,w)]
    def qb_ajuste(key,w,TIT):
        """(puntos a sumar al margen del local, {equipo: [titular, el que juega, puntos]})."""
        _,hq,aq,_,_=QBR.get(key,(0,None,None,None,None)); a_,h_=key.split('@'); pts=0.0; info={}
        if w==semq:      # la semana que viene: manda Sleeper (más al día); si no lo trae, nflverse
            hq=SL_QB.get(h_) or hq; aq=SL_QB.get(a_) or aq
        for t_,q_,sg in ((h_,hq,1),(a_,aq,-1)):
            if q_ and isinstance(q_,str) and TIT.get(t_) and _abq(q_)!=_abq(TIT[t_]):
                d_=QB_PTS*(qb_cal(q_,w)-qb_cal(TIT[t_],w)); pts+=sg*d_; info[t_]=[TIT[t_],q_,round(d_,1)]
        return pts,info
    def ats_prev(w):
        r={}
        for g_ in sorted((g_ for g_ in sched if g_['w']<w and g_.get('hs') is not None and g_.get('as_') is not None),key=lambda g_:g_['w']):
            L_=(T.get(str(g_['w']),{}).get(f"{g_['a']}@{g_['h']}") or {}).get('L')
            if L_ is None and g_.get('sp') is not None: L_=-g_['sp']
            if L_ is None: continue
            x_=(g_['hs']-g_['as_'])+L_; r[g_['h']]=x_; r[g_['a']]=-x_
        return r
    nuevos=0
    for w in sorted({g['w'] for g in sched}):
        if w<desde or w>semq: continue
        AP=ats_prev(w); TIT=qb_tit(w)
        G=[g for g in sched if g['w']==w and g.get('ko')]
        if not G: continue
        ko=lambda g:datetime.strptime(g['ko'],"%Y-%m-%dT%H:%MZ").replace(tzinfo=ZoneInfo("UTC"))
        g0=min(G,key=ko); fija=ahora>=ko(g0); W=T.get(str(w),{})
        if fija and W and all(f"{g['a']}@{g['h']}" in W for g in G): continue     # semana fija y completa
        for g in G:
            key=f"{g['a']}@{g['h']}"
            if fija and key in W: continue
            if fija:     # no se alcanzó a guardar antes de que empezara la semana: como se veía la mañana del primer partido
                N=net_dia(dia.get(g0['id'])); L=oficial(w).get(key); cierre=L is None
                if L is None: L=-g['sp'] if g.get('sp') is not None else None
            else:
                N=hoy; L=esp.get(key) if w==int(pw or 0) and key in esp else (-g['sp'] if g.get('sp') is not None else None); cierre=False
            nh,na=N.get(g['h']),N.get(g['a'])
            if nh is None or na is None or (isinstance(nh,float) and math.isnan(nh)) or (isinstance(na,float) and math.isnan(na)): continue
            m=k*(nh-na)+hf
            qinfo={}
            if w>=LPZ_V2 and not fija:
                try: qa,qinfo=qb_ajuste(key,w,TIT); m+=qa
                except Exception as ex_: print("QB:",key,ex_)
            pv=None
            ia,ih=imp(g.get('aml')),imp(g.get('hml'))
            if ia is not None and ih is not None: pv=ih/(ia+ih)
            pm=phi(m/13.45); ph=(pm+pv)/2 if pv is not None else pm
            x=dict(su=g['h'] if ph>=0.5 else g['a'],m=round(m,1))   # m = nuestra línea (margen del local) en ese momento
            if L is not None:
                if w>=LPZ_V2:
                    contra=-0.4*(AP.get(g['h'],0)-AP.get(g['a'],0)); v=(m+L)-hf+contra; x['v']=3
                    _,hq,aq,hr,ar=QBR.get(key,(0,None,None,None,None))
                    if qinfo:      # equipo sin su QB titular: la línea ya trae el ajuste; el pick con spread va por las demás señales
                        v=contra+1e-9; x['qb']=qinfo
                    x['ap']=[round(AP.get(g['h'],0),1),round(AP.get(g['a'],0),1)]
                    if hr is not None and ar is not None:
                        try: x['dd']=int(float(ar)-float(hr))
                        except Exception: pass
                    if not fija:
                        cl=clima(key,g)
                        if cl: x['cl']=cl
                    try:
                        if ar is not None and hr is not None and float(ar)-float(hr)>=3: v-=2; x['ds']=1   # visita descansada
                    except Exception: pass
                    x['t']=g['h'] if v>0 else g['a']
                else: x['t']=g['h'] if m+L>0 else g['a']
                x['L']=L
            if cierre: x['c']=1
            if W.get(key)!=x: nuevos+=1
            W[key]=x
        if W: T[str(w)]=W
    # ----- Survivor de La Pizarra (una vida, desde la semana 5 de 2026) -----
    # Cada semana reparte los equipos que no ha usado entre TODAS las semanas que faltan (asignación húngara: la
    # combinación con la mayor probabilidad de sobrevivir completa) y se queda con el de esta semana. Así no gasta
    # temprano a los equipos que le van a servir después. Misma regla del jueves que los picks.
    SVD=5 if S==2026 else 1
    SV=H.setdefault('surv',{}).setdefault(str(S),{})
    finales=max(g['w'] for g in sched)
    def prob(N,g,vegas):
        nh,na=N.get(g['h']),N.get(g['a'])
        if nh is None or na is None: return None
        mm=k*(nh-na)+hf
        if vegas:
            try: mm+=qb_ajuste(f"{g['a']}@{g['h']}",g['w'],qb_tit(g['w']))[0]
            except Exception: pass
        ph=phi(mm/13.45)
        if vegas:
            ia,ih=imp(g.get('aml')),imp(g.get('hml'))
            if ia is not None and ih is not None: ph=(ph+ih/(ia+ih))/2
        return ph
    for w in range(SVD,semq+1):
        G=[g for g in sched if g['w']==w and g.get('ko')]
        if not G: continue
        ko=lambda g:datetime.strptime(g['ko'],"%Y-%m-%dT%H:%MZ").replace(tzinfo=ZoneInfo("UTC"))
        g0=min(G,key=ko); fija=ahora>=ko(g0)
        if fija and str(w) in SV: continue
        N=net_dia(dia.get(g0['id'])) if fija else hoy
        usados={x['t'] for ww,x in SV.items() if int(ww)<w}
        semanas=list(range(w,finales+1)); equipos=sorted({t for g in sched for t in (g['a'],g['h'])}-usados)
        if not equipos: continue
        C=[]
        for ww in semanas:
            fila=[]
            for t in equipos:
                g=next((g for g in sched if g['w']==ww and t in (g['a'],g['h'])),None)
                pp=prob(N,g,ww==w) if g else None
                if pp is not None and g['h']!=t: pp=1-pp
                fila.append(-math.log(max(pp,1e-4)) if pp is not None else 10.0)
            C.append(fila)
        if len(semanas)>len(equipos): semanas=semanas[:len(equipos)]; C=C[:len(equipos)]
        a=_hungaro(C); t=equipos[a[0]]
        g=next(g for g in G if t in (g['a'],g['h'])); pp=prob(N,g,True); pp=pp if g['h']==t else 1-pp
        x=dict(t=t,k=f"{g['a']}@{g['h']}",p=round(pp,3))
        if SV.get(str(w))!=x: nuevos+=1
        SV[str(w)]=x
    out['lpzs']=SV
    if SV: print("Survivor de La Pizarra: "+", ".join(f"sem. {w_} {x['t']} ({round(x['p']*100)}%)" for w_,x in sorted(SV.items(),key=lambda z:int(z[0]))))
    os.makedirs(os.path.dirname(ruta),exist_ok=True)
    json.dump(H,open(ruta,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
    out['lpz']={w:v for w,v in T.items() if v}
    # récord (solo para el log)
    res={f"{g['a']}@{g['h']}":(g['as_'],g['hs']) for g in sched if g['hs'] is not None}; R={'ats':[0,0,0],'su':[0,0,0]}
    for w,G in T.items():
        for key,x in G.items():
            if key not in res: continue
            a,h=key.split('@'); sa,sh=res[key]
            if 't' in x: d=(sh-sa)+x['L']; c=h if d>0 else a if d<0 else None; R['ats'][2 if c is None else 0 if c==x['t'] else 1]+=1
            wn=h if sh>sa else a if sa>sh else None; R['su'][2 if wn is None else 0 if wn==x['su'] else 1]+=1
    print(f"Picks de La Pizarra: {nuevos} nuevos o cambiados; temporada {R['ats'][0]}-{R['ats'][1]}-{R['ats'][2]} contra el spread, {R['su'][0]}-{R['su'][1]}-{R['su'][2]} sin spread")
try:
    _lpz()
except Exception as ex:
    print("Picks de La Pizarra: no se pudieron calcular:",ex)

# ---------- Liga MX: estadísticas de jugadores partido por partido (ESPN) ----------
import urllib.request
from datetime import date, timedelta
def espn(url):
    req=urllib.request.Request(url,headers={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36","Accept":"application/json,text/plain,*/*","Accept-Language":"es-MX,es;q=0.9,en;q=0.8","Referer":"https://www.espn.com/","Origin":"https://www.espn.com"})
    with urllib.request.urlopen(req,timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))
def mx_player_stats():
    base="https://site.api.espn.com/apis/site/v2/sports/soccer/mex.1"
    hoy=date.today().isoformat()
    base_sb=espn(f"{base}/scoreboard")
    lg=(base_sb.get("leagues") or [{}])[0]
    out['mx_logos']=[{"href":l.get("href"),"rel":l.get("rel",[])} for l in lg.get("logos",[])]
    cal=[(x if isinstance(x,str) else (x.get("startDate") or x.get("value") or ""))[:10] for x in lg.get("calendar",[])]
    fechas=[d for d in cal if d and d<=hoy]
    print(f"Liga MX: {len(fechas)} fechas jugadas en el calendario del torneo")
    eventos={}
    for d in fechas:   # ESPN organiza la Liga MX por día
        try:
            j=espn(f"{base}/scoreboard?dates={d.replace('-','')}")
            for e in j.get("events",[]):
                if e.get("status",{}).get("type",{}).get("state")=="post": eventos[e["id"]]=e
        except Exception as ex:
            print("  aviso fecha",d,ex)
    P={}
    def fila(pid,nombre,equipo,equipo_n,pos):
        if pid not in P: P[pid]=dict(n=nombre,t=equipo,tn=equipo_n,pos=pos,ap=0,g=0,as_=0,sh=None,sot=None,yc=0,rc=0,fc=None,fs=None,sv=None,gc=None)
        return P[pid]
    def suma(r,k,v):
        if v is None: return
        r[k]=(r[k] or 0)+v
    fuente="resumen"
    con_stats=0
    for eid,e in list(eventos.items()):
        if eid=="_diag": continue
        comp=(e.get("competitions") or [{}])[0]
        equipos={c["team"]["id"]:(c["team"].get("abbreviation",""),c["team"].get("displayName","")) for c in comp.get("competitors",[]) if "team" in c}
        usado=False
        try:
            sm=espn(f"{base}/summary?event={eid}")
            if not eventos.get("_diag"):
                eventos["_diag"]=True
                ros=sm.get("rosters") or []
                ej=((ros[0].get("roster") or [{}])[0].get("stats") or []) if ros else []
                print("  diagnóstico resumen: claves",list(sm.keys())[:15],"| rosters:",len(ros),"| stats ejemplo:",[x.get("name") for x in ej][:12])
            for ros in sm.get("rosters",[]):
                tid=str(ros.get("team",{}).get("id",""))
                ab,tn=equipos.get(tid,(ros.get("team",{}).get("abbreviation",""),ros.get("team",{}).get("displayName","")))
                for p in ros.get("roster",[]):
                    a=p.get("athlete",{})
                    st={x.get("name"):x.get("value") for x in p.get("stats",[]) if isinstance(x,dict)}
                    jugo=p.get("starter") or p.get("subbedIn") or (st.get("appearances") or 0)>0
                    if not st and not jugo: continue
                    r=fila(a.get("id"),a.get("displayName"),ab,tn,(p.get("position") or {}).get("abbreviation",""))
                    if jugo: r["ap"]+=1
                    def v(*ks):
                        for k in ks:
                            if st.get(k) is not None:
                                try: return float(st[k])
                                except Exception: pass
                        return None
                    suma(r,"g",v("totalGoals","goals")); suma(r,"as_",v("goalAssists","assists"))
                    suma(r,"sh",v("totalShots","shots")); suma(r,"sot",v("shotsOnTarget"))
                    suma(r,"yc",v("yellowCards")); suma(r,"rc",v("redCards"))
                    suma(r,"fc",v("foulsCommitted")); suma(r,"fs",v("foulsSuffered"))
                    suma(r,"sv",v("saves")); suma(r,"gc",v("goalsConceded"))
                    if st: usado=True
        except Exception as ex:
            print("  aviso resumen",eid,ex)
        if usado: con_stats+=1; continue
        # Respaldo: goles y tarjetas desde los eventos del marcador
        fuente="eventos"
        for det in comp.get("details",[]):
            tipo=(det.get("type") or {}).get("text","").lower()
            for a in det.get("athletesInvolved",[])[:1]:
                tid=str((a.get("team") or det.get("team") or {}).get("id",""))
                ab,tn=equipos.get(tid,("",""))
                r=fila(a.get("id"),a.get("displayName"),ab,tn,(a.get("position") or {}).get("abbreviation","") if isinstance(a.get("position"),dict) else "")
                if det.get("scoringPlay") and not det.get("ownGoal"): r["g"]+=1
                elif det.get("redCard") or "red" in tipo: r["rc"]+=1
                elif det.get("yellowCard") or "yellow" in tipo: r["yc"]+=1
    filas=[]
    for pid,r in P.items():
        if not r["n"]: continue
        pg=(r["pos"] or "M")[0].upper(); pg=pg if pg in "GDMF" else "M"
        filas.append(dict(id=pid,n=r["n"],t=r["t"],tn=r["tn"],pos=r["pos"],pg=pg,ap=r["ap"] or None,g=int(r["g"]),**{"as":int(r["as_"])},
            sh=r["sh"],sot=r["sot"],yc=int(r["yc"]),rc=int(r["rc"]),fc=r["fc"],fs=r["fs"],sv=r["sv"],gc=r["gc"]))
    eventos.pop("_diag",None)
    print(f"Liga MX: {len(eventos)} partidos terminados, {con_stats} con estadísticas por jugador, {len(filas)} jugadores")
    return filas
# ---------- Sportmonks: estadísticas de jugadores del torneo (licencia comercial) ----------
# Pide a Sportmonks (secreto SPORTMONKS_KEY) todos los partidos terminados del torneo actual con sus
# alineaciones y eventos, y suma partido por partido. Goles, asistencias y tarjetas salen de los eventos;
# minutos, tiros, faltas y atajadas de las estadísticas de cada jugador. Mismos campos que usa la página.
SMK=os.environ.get("SPORTMONKS_KEY","").strip()
SM_ESCUDOS=True   # mismo interruptor que en template.html
def sm(ruta,**q):
    url="https://api.sportmonks.com/v3/football/"+ruta+("?"+urllib.parse.urlencode(q,safe=";:,") if q else "")
    req=urllib.request.Request(url,headers={"Authorization":SMK,"Accept":"application/json","User-Agent":"LaPizarra/1.0"})
    with urllib.request.urlopen(req,timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))
def sm_all(ruta,**q):
    res=[]
    for page in range(1,40):
        j=sm(ruta,per_page=25,page=page,**q); d=j.get("data") or []
        res+=d if isinstance(d,list) else [d]
        if not (j.get("pagination") or {}).get("has_more"): break
    return res
SM_FIN={"FT","AET","FT_PEN","AWARDED"}
def sm_tipo(n):
    n=(n or "").lower()
    if "own goal" in n: return "autogol"
    if "yellow/red" in n or "redcard" in n or "red card" in n: return "roja"
    if "yellowcard" in n or "yellow card" in n: return "amarilla"
    if n in ("goal","penalty"): return "gol"
    if "substitution" in n: return "cambio"
    return None
def sm_temporadas(liga_id):
    """Temporada actual (o la última) y las 2 anteriores de una liga."""
    L=sm(f"leagues/{liga_id}",include="currentSeason;seasons")["data"]
    ss=sorted([x for x in L.get("seasons") or [] if x.get("starting_at")],key=lambda x:x["starting_at"],reverse=True)
    S=L.get("currentseason") or L.get("current_season") or (ss[0] if ss else {})
    return S,[x for x in ss if x.get("id")!=S.get("id")][:2]
def sm_player_stats(liga_id,nombre,con_liguilla,S=None,stage_id=None):
    """Estadísticas de jugadores de una temporada (S) y, en Liga MX/Argentina, de un torneo (stage_id)."""
    if S is None: S=sm_temporadas(liga_id)[0]
    if not S.get("id"): print(f"{nombre} (Sportmonks): sin temporada actual"); return []
    ini=date.fromisoformat(S["starting_at"]); fin=min(date.today(),date.fromisoformat(S.get("ending_at") or date.today().isoformat())+timedelta(days=21))
    F={}
    a=ini
    while a<=fin:
        b=min(fin,a+timedelta(days=89))
        for f in sm_all(f"fixtures/between/{a}/{b}",filters=f"fixtureLeagues:{liga_id}",include="participants;scores;state;round;stage;events.type;lineups.details.type;lineups.position"):
            if f.get("season_id")==S["id"]: F[f["id"]]=f
        a=b+timedelta(days=1)
    F=list(F.values())
    if con_liguilla:   # Liga MX: solo el torneo actual (Apertura o Clausura) y su Liguilla
        num=lambda f:str((f.get("round") or {}).get("name") or "").isdigit()
        reg=[f for f in F if num(f)]
        cur=stage_id or next((f["stage_id"] for f in reg if (f.get("stage") or {}).get("is_current")),None) or (max(reg,key=lambda f:f["starting_at_timestamp"])["stage_id"] if reg else None)
        if cur and not any(f["stage_id"]==cur for f in reg): F=[]
        elif cur:
            t0=min(f["starting_at_timestamp"] for f in reg if f["stage_id"]==cur)
            base=((next((f for f in reg if f["stage_id"]==cur),{}).get("stage") or {}).get("name") or "").split(" ")[0].split(",")[0].split("-")[0].strip()
            F=[f for f in F if f["stage_id"]==cur or (not num(f) and f["starting_at_timestamp"]>=t0 and (not base or ((f.get("stage") or {}).get("name") or "").startswith(base)))]
    F=[f for f in F if (f.get("state") or {}).get("developer_name") in SM_FIN and (f.get("stage") or {}).get("type_id")!=225]   # 225 = rondas clasificatorias (amateur)
    P={}
    for f in F:
        part={p["id"]:p for p in f.get("participants") or []}
        goles={}
        for s in f.get("scores") or []:
            if s.get("description")=="CURRENT": goles[s.get("participant_id")]=(s.get("score") or {}).get("goals") or 0
        G,AS,YC,RC,ENTRA={}, {}, {}, {}, set()
        for e in f.get("events") or []:
            t=sm_tipo((e.get("type") or {}).get("name")); pid=e.get("player_id")
            if t=="gol":
                G[pid]=G.get(pid,0)+1
                if (e.get("type") or {}).get("name","").lower()=="goal" and e.get("related_player_id"): AS[e["related_player_id"]]=AS.get(e["related_player_id"],0)+1
            elif t=="amarilla": YC[pid]=YC.get(pid,0)+1
            elif t=="roja": RC[pid]=RC.get(pid,0)+1
            elif t=="cambio": ENTRA.add(pid)
        LU=f.get("lineups") or []
        filas={}
        for l in LU:
            if l.get("type_id")==11 and l.get("formation_field"):
                filas.setdefault(l["team_id"],[]).append(int(str(l["formation_field"]).split(":")[0]))
        for l in LU:
            det={(d.get("type") or {}).get("developer_name"):(d.get("data") or {}).get("value") for d in l.get("details") or []}
            tit=l.get("type_id")==11; mins=det.get("MINUTES_PLAYED")
            if not (tit or l.get("player_id") in ENTRA or (mins or 0)>0): continue
            tid=l.get("team_id"); eq=part.get(tid,{}); rival=next((k for k in part if k!=tid),None)
            fila=int(str(l["formation_field"]).split(":")[0]) if tit and l.get("formation_field") else None
            if fila: pos="G" if fila==1 else "D" if fila==2 else "F" if fila==max(filas.get(tid,[fila])) else "M"
            else:
                pn=((l.get("position") or {}).get("name") or "").lower()
                pos="G" if "goal" in pn else "D" if "def" in pn else "F" if ("att" in pn or "forw" in pn) else "M"
            pid=l.get("player_id")
            r=P.setdefault(pid,dict(id=pid,n=(l.get("player_name") or "").strip(),t=eq.get("short_code") or "",tn=eq.get("name") or "",
                logo=eq.get("image_path") if SM_ESCUDOS else None,pos=pos,ap=0,tit=0,min=0,g=0,as_=0,sh=0,sot=0,yc=0,rc=0,fc=0,fs=0,sv=0,gc=None,cs=None))
            if tit: r["pos"]=pos
            r["ap"]+=1; r["tit"]+=1 if tit else 0
            r["min"]+=mins or 0; r["g"]+=G.get(pid,0); r["as_"]+=AS.get(pid,0); r["yc"]+=YC.get(pid,0); r["rc"]+=RC.get(pid,0)
            for k,c in (("sh","SHOTS_TOTAL"),("sot","SHOTS_ON_TARGET"),("fc","FOULS"),("fs","FOULS_DRAWN"),("sv","SAVES")): r[k]+=det.get(c) or 0
            if tit and pos=="G":
                rec=goles.get(rival,0); r["gc"]=(r["gc"] or 0)+rec; r["cs"]=(r["cs"] or 0)+(1 if rec==0 else 0)
    res=[]
    for r in P.values():
        if not r["n"]: continue
        r["as"]=r.pop("as_"); r["pg"]=r["pos"]; r["g90"]=round(r["g"]*90/r["min"],2) if r["min"]>=90 else None
        res.append(r)
    print(f"{nombre} (Sportmonks): {len(F)} partidos terminados, {len(res)} jugadores")
    return res
# Ligas que salen de Sportmonks: clave en la página → (id en Sportmonks, nombre, ¿tiene Liguilla?)
SM_LIGAS={"mx":(743,"Liga MX",True),"eng":(8,"Premier League",False),"esp":(564,"La Liga",False),
          "ita":(384,"Serie A",False),"ger":(82,"Bundesliga",False),"fra":(301,"Ligue 1",False),
          "por":(462,"Liga Portugal",False),"sau":(944,"Liga Saudí",False),"arg":(636,"Liga Argentina",True),
          "fac":(24,"FA Cup",False),"efl":(27,"Carabao Cup",False),"cdr":(570,"Copa del Rey",False),"cit":(390,"Coppa Italia",False),
          "dfb":(109,"DFB-Pokal",False),"cdf":(307,"Coupe de France",False),"lib":(1122,"Copa Libertadores",False),
          "ccc":(1111,"Concachampions",False),"lgc":(3211,"Leagues Cup",False)}
# ---------- API-Football: estadísticas de jugadores (reemplazo de Sportmonks, plan Pro con licencia comercial) ----------
# Pide la temporada completa (1 pedido) y luego el detalle de los partidos terminados de 20 en 20 (fixtures?ids=, que
# trae alineaciones, eventos y estadísticas por jugador). Liga MX: un archivo por torneo (Apertura / Clausura).
# El plan Pro permite 5 pedidos por segundo: se espera 0.35 s entre pedidos y se reintenta si contesta "rateLimit".
AFK=os.environ.get("API_FOOTBALL_KEY","").strip()
AF_FIN={"FT","AET","PEN","AWD","WO"}
# Nombres y abreviaturas de siempre (las de API-Football vienen sin acentos y repetidas). Igual que AF_EQ en template.html.
AF_EQ={2278:("Guadalajara","GUA"),2279:("Tigres UANL","TUA"),2280:("Tijuana","TIJ"),2281:("Toluca","TOL"),2282:("Monterrey","MNT"),2283:("Atlas","ATS"),
       2285:("Santos Laguna","SLA"),2286:("Pumas UNAM","PUM"),2287:("América","AME"),2288:("Necaxa","NXA"),2289:("León","LEO"),2290:("Querétaro","QUE"),
       2291:("Puebla","PUE"),2292:("Pachuca","PCH"),2295:("Cruz Azul","CAZ"),2298:("Juárez","JUA"),2312:("Atlante","ATL"),2314:("Atlético San Luis","ASL"),14002:("Mazatlán","MAZ")}
AF_USADOS=[0]
# Caché de respuestas (29 oct 2026): cada corrida guarda lo que contestó API-Football en .afcache/ (GitHub la guarda entre
# corridas con actions/cache). Las corridas que dispara un cambio de código (push) usan lo guardado si tiene menos de AF_TTL
# segundos; las programadas (7 am y 11 pm) piden todo de nuevo. Así subir cambios no gasta pedidos (el 28 oct se acabaron
# los 7,500 del día con 21 corridas de 360 pedidos).
import hashlib
AF_CACHE=os.path.join(os.path.dirname(os.path.abspath(__file__)),".afcache"); AF_TTL=int(os.environ.get("AF_TTL","0") or 0); AF_DE_CACHE=[0]
def af(ruta,**q):
    url="https://v3.football.api-sports.io/"+ruta+("?"+urllib.parse.urlencode(q) if q else "")
    ck=os.path.join(AF_CACHE,hashlib.sha1(url.encode()).hexdigest()+".json")
    if AF_TTL and os.path.exists(ck) and time.time()-os.path.getmtime(ck)<AF_TTL:
        try:
            AF_DE_CACHE[0]+=1; return json.load(open(ck,encoding="utf-8"))
        except Exception: pass
    r=_af_pide(url)
    try:
        os.makedirs(AF_CACHE,exist_ok=True); json.dump(r,open(ck,"w",encoding="utf-8"),separators=(",",":"))
    except Exception: pass
    return r
AF_AGOTADO=[False]
def _af_pide(url):
    if AF_AGOTADO[0]: raise RuntimeError("API-Football: sin pedidos hoy")
    for intento in range(4):
        time.sleep(0.35)
        req=urllib.request.Request(url,headers={"x-apisports-key":AFK,"Accept":"application/json","User-Agent":"LaPizarra/1.0 (+https://lapizarra.mx)"})
        with urllib.request.urlopen(req,timeout=90) as r:
            j=json.loads(r.read().decode("utf-8"))
        AF_USADOS[0]+=1
        e=j.get("errors")
        if e and "rateLimit" in json.dumps(e) and intento<3: time.sleep(2+3*intento); continue
        if e and "request limit" in json.dumps(e).lower():   # se acabaron los pedidos del día: se usa lo de la página anterior
            if not AF_AGOTADO[0]: print("API-Football: se acabaron los pedidos del día; el fútbol se queda como estaba en la página anterior")
            AF_AGOTADO[0]=True; raise RuntimeError("API-Football: sin pedidos hoy")
        if e and (not isinstance(e,list) or e): raise RuntimeError(f"API-Football {ruta}: {e}")
        return j.get("response") or []
    return []
AF_NOMBRE={"Atletico Madrid":"Atlético Madrid","Paris Saint Germain":"Paris Saint-Germain","Alaves":"Alavés","Cadiz":"Cádiz","Almeria":"Almería","Leganes":"Leganés",
           "Malaga":"Málaga","Borussia Monchengladbach":"Borussia Mönchengladbach","Heart Of Midlothian":"Heart of Midlothian"}
AF_EQUIPOS={}   # liga → [[id, nombre]] de la temporada actual (para "Mis equipos", 8 oct 2026)
def af_codigos(lid,temporada):
    """Abreviatura única por equipo (las de API-Football a veces se repiten o faltan)."""
    T=af("teams",league=lid,season=temporada); cods={}; usados=set()
    if lid not in AF_EQUIPOS: AF_EQUIPOS[lid]=sorted([[t["team"]["id"],AF_EQ.get(t["team"]["id"],(None,))[0] or AF_NOMBRE.get(t["team"].get("name"),t["team"].get("name") or "")] for t in T],key=lambda x:x[1])
    for t in T:
        tid=t["team"]["id"]; c=(AF_EQ.get(tid,(None,None))[1] or t["team"].get("code") or "".join(w[0] for w in (t["team"].get("name") or "X").split())[:3]).upper()
        base,n=c,2
        while c in usados: c=f"{base[:2]}{n}"; n+=1
        usados.add(c); cods[tid]=c
    return cods
AF_TORNEO_NOM={"apertura":"Apertura","clausura":"Clausura","1st phase":"Apertura","2nd phase":"Clausura"}   # Argentina 2025: "1st/2nd Phase"
def af_torneo_pref(f):
    r=str((f.get("league") or {}).get("round") or "").lower()
    return next((v for k,v in AF_TORNEO_NOM.items() if r.startswith(k)),None)
def af_marca_torneos(F):
    """Torneo de cada partido; las eliminatorias sin prefijo (Argentina 2025: "Round of 16") van al torneo cuya fase regular terminó antes."""
    ult=None
    for f in sorted(F,key=lambda f:f["fixture"]["timestamp"]):
        t=af_torneo_pref(f)
        if t: f["_t"]=t
        if t and af_regular(f): ult=t
        elif not t and not af_regular(f) and ult: f["_t"]=ult
    return F
def af_torneo(f):
    return f["_t"] if "_t" in f else af_torneo_pref(f)
def af_regular(f):
    return str((f.get("league") or {}).get("round") or "").rsplit("-",1)[-1].strip().isdigit()
def af_torneo_actual(F,ahora=None):
    reg=[f for f in F if af_regular(f) and af_torneo(f)]
    if not reg: return None
    now=ahora or time.time(); ts=lambda f:f["fixture"]["timestamp"]
    ya=[f for f in reg if ts(f)<=now]
    t=af_torneo(max(ya,key=ts) if ya else min(reg,key=ts))
    # 2 dic 2026 (Clausura 2027): cuando el torneo ya terminó, se pasa al siguiente ANTES de que empiece, para que la jornada 1
    # de la quiniela y del Survivor se abra a tiempo. "Terminó" = ya se jugó su final (o, si no se encuentra, falta menos de una
    # semana para el siguiente) y no queda ningún partido suyo por jugarse.
    fut=[f for f in reg if ts(f)>now and af_torneo(f)!=t]
    if fut:
        sig=min(fut,key=ts); FINS=("FT","AET","PEN","AWD","WO")
        st=lambda f:(f["fixture"].get("status") or {}).get("short")
        mio=[f for f in F if af_torneo(f)==t]
        pend=[f for f in mio if st(f) not in FINS+("PST","CANC","ABD") and ts(f)>now-4*3600]
        rd=lambda f:str((f.get("league") or {}).get("round") or "").lower()
        final=[f for f in mio if "final" in rd(f) and "semi" not in rd(f) and "quarter" not in rd(f) and "1/" not in rd(f)]
        # (2 dic) 3 días de gracia después de la final: la portada del campeón y "Así quedó mi Llave" usan los datos del torneo
        if not pend and ((final and all(st(f) in FINS for f in final) and now-max(ts(f) for f in final)>3*86400) or ts(sig)-now<7*86400): t=af_torneo(sig)
    return t
# El jugador del día (27 nov 2026): juego tipo Wordle. Lista de jugadores de la Liga MX con minutos en el torneo actual y su edad,
# nacionalidad y foto (API-Football /players, ~25 páginas, con caché). La página escoge al del día con la fecha (igual para todos).
NAC_ES={"Mexico":"México","Argentina":"Argentina","Colombia":"Colombia","Uruguay":"Uruguay","Paraguay":"Paraguay","Chile":"Chile","Ecuador":"Ecuador",
  "Peru":"Perú","Brazil":"Brasil","Venezuela":"Venezuela","Bolivia":"Bolivia","USA":"Estados Unidos","Canada":"Canadá","Costa-Rica":"Costa Rica",
  "Costa Rica":"Costa Rica","Panama":"Panamá","Honduras":"Honduras","Guatemala":"Guatemala","El-Salvador":"El Salvador","El Salvador":"El Salvador",
  "Jamaica":"Jamaica","Haiti":"Haití","Cuba":"Cuba","Spain":"España","Portugal":"Portugal","France":"Francia","Italy":"Italia","Germany":"Alemania",
  "Netherlands":"Países Bajos","Belgium":"Bélgica","England":"Inglaterra","Croatia":"Croacia","Serbia":"Serbia","Greece":"Grecia","Switzerland":"Suiza",
  "Nigeria":"Nigeria","Ghana":"Ghana","Cameroon":"Camerún","Senegal":"Senegal","Ivory-Coast":"Costa de Marfil","Morocco":"Marruecos","Japan":"Japón",
  "South-Korea":"Corea del Sur","Australia":"Australia","Dominican-Republic":"República Dominicana","Curacao":"Curazao","Suriname":"Surinam",
  # 1 dic 2026: para el jugador del día de Europa
  "Scotland":"Escocia","Wales":"Gales","Northern-Ireland":"Irlanda del Norte","Ireland":"Irlanda","Republic-of-Ireland":"Irlanda","Denmark":"Dinamarca","Sweden":"Suecia",
  "Norway":"Noruega","Finland":"Finlandia","Iceland":"Islandia","Poland":"Polonia","Czech-Republic":"Chequia","Czechia":"Chequia","Slovakia":"Eslovaquia","Austria":"Austria",
  "Hungary":"Hungría","Slovenia":"Eslovenia","Bosnia":"Bosnia","Bosnia-and-Herzegovina":"Bosnia","Montenegro":"Montenegro","Albania":"Albania","Kosovo":"Kosovo",
  "North-Macedonia":"Macedonia del Norte","Bulgaria":"Bulgaria","Romania":"Rumania","Ukraine":"Ucrania","Russia":"Rusia","Georgia":"Georgia","Armenia":"Armenia",
  "Turkey":"Turquía","Türkiye":"Turquía","Israel":"Israel","Cyprus":"Chipre","Luxembourg":"Luxemburgo","Lithuania":"Lituania","Latvia":"Letonia","Estonia":"Estonia",
  "Belarus":"Bielorrusia","Moldova":"Moldavia","Malta":"Malta","Egypt":"Egipto","Algeria":"Argelia","Tunisia":"Túnez","Mali":"Malí","Guinea":"Guinea",
  "Guinea-Bissau":"Guinea-Bisáu","Burkina-Faso":"Burkina Faso","Gambia":"Gambia","Congo":"Congo","Congo-DR":"RD del Congo","DR-Congo":"RD del Congo","Gabon":"Gabón",
  "Angola":"Angola","Zambia":"Zambia","Zimbabwe":"Zimbabue","South-Africa":"Sudáfrica","Kenya":"Kenia","Cape-Verde-Islands":"Cabo Verde","Cape-Verde":"Cabo Verde",
  "Benin":"Benín","Togo":"Togo","Sierra-Leone":"Sierra Leona","Equatorial-Guinea":"Guinea Ecuatorial","Mozambique":"Mozambique","Iran":"Irán","Iraq":"Irak",
  "Saudi-Arabia":"Arabia Saudita","Qatar":"Catar","Uzbekistan":"Uzbekistán","China":"China","New-Zealand":"Nueva Zelanda","Trinidad-and-Tobago":"Trinidad y Tobago",
  "Côte-d'Ivoire":"Costa de Marfil","Korea-Republic":"Corea del Sur","Central-African-Republic":"República Centroafricana","Bosnia-and-Herzegovina":"Bosnia",
  "Republic-of-Ireland":"Irlanda","Guadeloupe":"Guadalupe","Martinique":"Martinica","French-Guiana":"Guayana Francesa","Comoros":"Comoras","Madagascar":"Madagascar","Burundi":"Burundi","Sudan":"Sudán","Libya":"Libia"}
REG_NAC={"Sudamérica":["Argentina","Colombia","Uruguay","Paraguay","Chile","Ecuador","Peru","Brazil","Venezuela","Bolivia"],
  "Norte y Centroamérica":["Mexico","USA","Canada","Costa-Rica","Costa Rica","Panama","Honduras","Guatemala","El-Salvador","El Salvador","Jamaica","Haiti","Cuba","Dominican-Republic","Curacao","Suriname"],
  "África":["Nigeria","Ghana","Cameroon","Senegal","Ivory-Coast","Morocco","Egypt","Algeria","Tunisia","Mali","Guinea","Guinea-Bissau","Burkina-Faso","Gambia","Congo","Congo-DR","DR-Congo",
    "Gabon","Angola","Zambia","Zimbabwe","South-Africa","Kenya","Cape-Verde-Islands","Cape-Verde","Benin","Togo","Sierra-Leone","Equatorial-Guinea","Mozambique","Comoros","Madagascar","Burundi","Sudan","Libya"],
  "Asia y Oceanía":["Japan","South-Korea","Australia","Iran","Iraq","Saudi-Arabia","Qatar","Uzbekistan","China","New-Zealand","Israel"]}
REG_NAC["Norte y Centroamérica"]+=["Trinidad-and-Tobago","Guadeloupe","Martinique","French-Guiana"]
# El del día lo escoge el build y no cambia una vez escrito (dia = {fecha: id}); hoy y los 6 días que siguen, sin repetir en 60 días.
def jd_escribe(clave,season,L,cand,**extra):
    from datetime import timedelta
    import random
    ruta=os.path.join("docs","datos",f"jdia_{clave}.json")
    try: dia=(json.load(open(ruta,encoding="utf-8")).get("dia") or {})
    except Exception: dia={}
    hoy=datetime.now(ZoneInfo("America/Mexico_City")).date()
    for k in range(7):
        f=(hoy+timedelta(days=k)).isoformat()
        if f in dia or not cand: continue
        rec={v for d,v in dia.items() if d>=(hoy-timedelta(days=60)).isoformat()}
        op=[c for c in cand if c not in rec] or cand
        dia[f]=random.Random(f"jdia-{clave if clave!='mx' else ''}{f}").choice(op)
    dia={d:v for d,v in sorted(dia.items()) if d>=(hoy-timedelta(days=90)).isoformat()}
    json.dump(dict(t=datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ"),s=season,dia=dia,L=L,**extra),open(ruta,"w",encoding="utf-8"),ensure_ascii=False,separators=(",",":"))
    print(f"Jugador del día {clave}: {len(L)} jugadores, {len(cand)} candidatos")

# Perfiles de API-Football (nacionalidad, edad) de una liga; se guardan 6 días en .afcache para no gastar pedidos.
def jd_perfiles(lid,season):
    ruta=os.path.join(AF_CACHE,f"jd_perf_{lid}_{season}.json")
    try:
        if time.time()-os.path.getmtime(ruta)<6*86400: return {int(k):v for k,v in json.load(open(ruta,encoding="utf-8")).items()}
    except Exception: pass
    P={}
    for pg in range(1,61):
        R=af("players",league=lid,season=season,page=pg)
        for x in R or []:
            pl=x.get("player") or {}
            if pl.get("id"): P[pl["id"]]={"nationality":pl.get("nationality"),"age":pl.get("age"),"firstname":pl.get("firstname"),"lastname":pl.get("lastname")}
        if not R or len(R)<20: break
    try: os.makedirs(AF_CACHE,exist_ok=True); json.dump(P,open(ruta,"w",encoding="utf-8"))
    except Exception: pass
    return P

REG_NAC["África"]+=["Côte-d'Ivoire","Central-African-Republic"]; REG_NAC["Asia y Oceanía"]+=["Korea-Republic"]
JD_NA=lambda na:str(na or "").replace(" ","-")   # API-Football a veces manda "North Macedonia" y a veces "North-Macedonia"
JD_REG=lambda na:next((k for k,v in REG_NAC.items() if JD_NA(na) in v),"Europa" if na else "")
# En el de Europa, "cerca" en país = misma zona de Europa (si no, casi todos serían "Europa")
JD_REG_EU={"Islas Británicas":["England","Scotland","Wales","Northern-Ireland","Ireland","Republic-of-Ireland"],
  "Europa del sur":["Spain","Portugal","Italy","Greece","Malta","Cyprus"],
  "Europa central":["France","Germany","Netherlands","Belgium","Switzerland","Austria","Luxembourg"],
  "Países nórdicos":["Denmark","Sweden","Norway","Finland","Iceland"],
  "Balcanes":["Croatia","Serbia","Slovenia","Bosnia","Bosnia-and-Herzegovina","Montenegro","Albania","Kosovo","North-Macedonia"],
  "Europa del este":["Poland","Czech-Republic","Czechia","Slovakia","Hungary","Romania","Bulgaria","Ukraine","Russia","Belarus","Moldova","Lithuania","Latvia","Estonia","Georgia","Armenia","Turkey","Türkiye","Israel"]}
def jd_reg_eu(na):
    na=JD_NA(na); return next((k for k,v in JD_REG_EU.items() if na in v),None) or JD_REG(na)
def jd_nombre(nom,pl):
    if pl.get("firstname") and pl.get("lastname") and "." in nom: return f'{pl["firstname"].split()[0]} {pl["lastname"]}'
    return nom

# Europa (1 dic 2026): Premier, LaLiga, Serie A, Bundesliga y Ligue 1 en un solo juego.
JD_EU={"eng":"Premier","esp":"LaLiga","ita":"Serie A","ger":"Bundesliga","fra":"Ligue 1"}
JD_EU_FILAS={}
JD_GRANDES={"real madrid","barcelona","atletico madrid","manchester city","arsenal","liverpool","chelsea","manchester united","tottenham",
  "bayern munchen","bayern munich","borussia dortmund","bayer leverkusen","paris saint germain","marseille","inter","ac milan","juventus","napoli","as roma","roma"}
def jdNorm_eq(t):
    import unicodedata
    return " ".join(unicodedata.normalize("NFD",str(t or "")).encode("ascii","ignore").decode().lower().replace("-"," ").split())
def jd_europa():
    L=[]
    for clave,(lid,season,filas) in JD_EU_FILAS.items():
        P=jd_perfiles(lid,season)
        for r in filas:
            pl=P.get(r["id"]) or {}
            if r.get("min",0)<450 or not pl.get("nationality"): continue
            na=JD_NA(pl["nationality"])
            L.append([r["id"],jd_nombre(r["n"],pl),r["t"],r.get("tn") or "",r.get("pg") or r.get("pos"),r.get("nu"),pl.get("age"),NAC_ES.get(na,na.replace("-"," ")),jd_reg_eu(na),r.get("g",0),r.get("min",0),JD_EU[clave],r.get("as",0)])
    if len(L)<300: print("Jugador del día eu: muy pocos jugadores",len(L)); return
    L.sort(key=lambda z:-z[10])
    # Que sean conocidos: los 70 con más goles + asistencias, y los titulares de los equipos grandes.
    top=sorted([z for z in L if z[10]>=700],key=lambda z:-(z[9]+0.7*z[12]))[:70]
    cand=list(dict.fromkeys([z[0] for z in top]+[z[0] for z in L if z[10]>=900 and jdNorm_eq(z[3]) in JD_GRANDES]))
    jd_escribe("eu",max(v[1] for v in JD_EU_FILAS.values()),L,cand)

# NFL (1 dic 2026): de nflverse (roster de la semana más reciente + estadísticas de la temporada).
# Equipo de la semana NFL (2 dic 2026): con las estadísticas de nflverse de la última semana que ya terminó completa.
# QB, 2 RB, 3 WR, TE (por puntos de fantasy PPR) y 3 defensivos (capturas, intercepciones, balones sueltos, TFL, TD).
# docs/datos/nfl_semana.json = {s, w, xi: [[pos, id, nombre, equipo, línea, puntos, foto]], mvp, def_mvp}
def nfl_semana(S, ps, full):
    hechas=[int(w) for w,g in full.groupby("week") if g.result.notna().all()]
    if not hechas: return
    w=max(hechas); X=ps[ps.week==w].copy()
    if len(X)<200: print("Equipo de la semana NFL: pocos datos",len(X)); return
    n=lambda r,c:float(r.get(c) or 0) if r.get(c)==r.get(c) else 0.0
    def linea(r):
        p=r["position"]; t=[]
        if n(r,"passing_yards")>=100: t.append(f"{int(n(r,'passing_yards'))} yds de pase")
        if n(r,"passing_tds"): t.append(f"{int(n(r,'passing_tds'))} TD de pase")
        if n(r,"rushing_yards")>=30 or p=="RB": t.append(f"{int(n(r,'rushing_yards'))} yds por tierra")
        if n(r,"receptions") and p in ("WR","TE","RB"): t.append(f"{int(n(r,'receptions'))} rec, {int(n(r,'receiving_yards'))} yds")
        td=int(n(r,"rushing_tds")+n(r,"receiving_tds"))
        if td: t.append(f"{td} TD" + (" por tierra" if p=="QB" else ""))
        return " · ".join(t[:3])
    def dlinea(r):
        t=[]
        for c,nm in (("def_sacks","capt."),("def_interceptions","INT"),("def_fumbles_forced","bal. sueltos"),("def_tackles_for_loss","TFL"),("def_tds","TD")):
            v=n(r,c)
            if v: t.append(f"{v:g} {nm}")
        return " · ".join(t[:3])
    foto=lambda r:str(r.get("headshot_url") or "").replace("https://static.www.nfl.com/image/upload/f_auto,q_auto/league/","")
    X["_pp"]=X["fantasy_points_ppr"].fillna(0)
    X["_dp"]=(2*X.def_sacks.fillna(0)+3*X.def_interceptions.fillna(0)+2.5*X.def_fumbles_forced.fillna(0)+X.def_tackles_for_loss.fillna(0)
              +6*X.def_tds.fillna(0)+0.5*X.def_pass_defended.fillna(0)+0.25*X.def_qb_hits.fillna(0)+0.1*(X.def_tackles_solo.fillna(0)))
    xi=[]
    for pos,k in (("QB",1),("RB",2),("WR",3),("TE",1)):
        for _,r in X[X.position==pos].sort_values("_pp",ascending=False).head(k).iterrows():
            xi.append([pos,r.player_id,r.player_display_name,r.team,linea(r),round(float(r._pp),1),foto(r)])
    for _,r in X[X.position_group.isin(["DL","LB","DB"])].sort_values("_dp",ascending=False).head(3).iterrows():
        xi.append(["DEF",r.player_id,r.player_display_name,r.team,dlinea(r),round(float(r._dp),1),foto(r)])
    m=X.sort_values("_pp",ascending=False).iloc[0]
    out_=dict(s=int(S),w=w,xi=xi,mvp=[m.position,m.player_id,m.player_display_name,m.team,linea(m),round(float(m._pp),1),foto(m)])
    ruta=os.path.join(aqui,'docs','datos','nfl_semana.json')
    with open(ruta,'w',encoding='utf-8') as f_: json.dump(out_,f_,ensure_ascii=False,separators=(",",":"))
    print(f"Equipo de la semana NFL: semana {w}, MVP {m.player_display_name} ({round(float(m._pp),1)} pts)")


def jd_nfl(S):
    from datetime import date as _d
    ro=nfl.load_rosters(S).to_pandas(); st=nfl.load_player_stats(S).to_pandas()
    st=st[st.season_type=="REG"] if "season_type" in st.columns else st
    tm=nfl.load_teams().to_pandas().set_index("team_abbr")
    ro=ro.sort_values("week").drop_duplicates("gsis_id",keep="last")
    ro=ro[ro.status=="ACT"]
    num=lambda c:st[c].fillna(0) if c in st.columns else 0
    st=st.assign(_td=num("passing_tds")+num("rushing_tds")+num("receiving_tds")+(num("def_tds") if "def_tds" in st.columns else 0),_ff=num("fantasy_points_ppr"),_j=1)
    ag=st.groupby("player_id").agg(td=("_td","sum"),ff=("_ff","sum"),j=("_j","sum"))
    hoy=_d.today(); L=[]; grupos={}
    for r in ro.itertuples():
        if r.gsis_id not in ag.index or not r.team or r.team not in tm.index: continue
        a=ag.loc[r.gsis_id]
        try: bd=_d.fromisoformat(str(r.birth_date)[:10]); edad=hoy.year-bd.year-((hoy.month,hoy.day)<(bd.month,bd.day))
        except Exception: edad=None
        div=str(tm.loc[r.team].get("team_division") or "")
        nu=int(r.jersey_number) if r.jersey_number==r.jersey_number and r.jersey_number is not None else None
        L.append([r.gsis_id,r.full_name,r.team,str(tm.loc[r.team].get("team_nick") or r.team),r.position,nu,edad,div,
                  int(r.years_exp) if r.years_exp==r.years_exp else None,int(a.td),int(a.j),round(float(a.ff),1),str(r.headshot_url or "").replace("https://static.www.nfl.com/image/upload/f_auto,q_auto/league/","")])
    if len(L)<500: print("Jugador del día nfl: muy pocos jugadores",len(L)); return
    L.sort(key=lambda z:-z[11])
    cand=[]
    for p,n in (("QB",20),("RB",28),("WR",36),("TE",12)):
        cand+=[z[0] for z in L if z[4]==p and z[10]>=5][:n]
    jd_escribe("nfl",S,L,cand)

def jugador_del_dia_datos(lid,season,filas):
    from datetime import timedelta
    P={}
    for pg in range(1,41):
        R=af("players",league=lid,season=season,page=pg)
        for x in R or []:
            pl=x.get("player") or {}; P[pl.get("id")]=pl
        if not R or len(R)<20: break
    reg=lambda na:next((k for k,v in REG_NAC.items() if na in v),"Europa" if na else "")
    L=[]
    for r in filas:
        pl=P.get(r["id"]) or {}
        if r.get("min",0)<450 or not pl.get("nationality"): continue
        na=pl["nationality"]; nom=r["n"]
        if pl.get("firstname") and pl.get("lastname") and "." in nom:
            nom=f'{pl["firstname"].split()[0]} {pl["lastname"]}'
        L.append([r["id"],nom,r["t"],r.get("tn") or "",r.get("pg") or r.get("pos"),r.get("nu"),pl.get("age"),NAC_ES.get(na,na.replace("-"," ")),reg(na),r.get("g",0),r.get("min",0)])
    L.sort(key=lambda z:-z[10])
    cand=[z[0] for z in L if z[10]>=900 and z[5]]
    jd_escribe("mx",season,L,cand)
    print(f"Jugador del día: {len(L)} jugadores ({len(P)} perfiles de API-Football), {len(cand)} candidatos")

def af_player_stats(lid,nombre,F,torneo=None,cods=None,sin_previas=False,sin_clasif=False):
    """Suma partido por partido las estadísticas de jugadores de los partidos terminados de F (de un torneo, si se da)."""
    if torneo: F=[f for f in F if af_torneo(f)==torneo]
    if sin_clasif:    # copas: fuera las rondas clasificatorias y preliminares (equipos amateur)
        F=[f for f in F if not any(x in str((f.get("league") or {}).get("round") or "").lower() for x in ("qualif","prelim"))]
    if sin_previas:   # Champions: fuera las rondas clasificatorias (antes de la fase de liga)
        g=[f["fixture"]["timestamp"] for f in F if af_regular(f)]
        if g: F=[f for f in F if af_regular(f) or f["fixture"]["timestamp"]>=min(g)]
    F=[f for f in F if (f["fixture"].get("status") or {}).get("short") in AF_FIN]
    cods=cods or {}
    ids=[f["fixture"]["id"] for f in F]; D=[]
    for i in range(0,len(ids),20): D+=af("fixtures",ids="-".join(str(x) for x in ids[i:i+20]))
    P={}; con=0
    for f in D:
        eq={f["teams"]["home"]["id"]:f["teams"]["home"],f["teams"]["away"]["id"]:f["teams"]["away"]}
        goles={f["teams"]["home"]["id"]:(f.get("goals") or {}).get("home") or 0,f["teams"]["away"]["id"]:(f.get("goals") or {}).get("away") or 0}
        pos_xi={}
        for L in f.get("lineups") or []:
            xi=L.get("startXI") or []
            filas=[int(str(p["player"].get("grid")).split(":")[0]) for p in xi if p["player"].get("grid")]
            for p in xi:
                g=p["player"].get("grid")
                if g:
                    fila=int(str(g).split(":")[0]); pos_xi[p["player"]["id"]]="G" if fila==1 else "D" if fila==2 else "F" if fila==max(filas) else "M"
                else: pos_xi[p["player"]["id"]]=p["player"].get("pos") or "M"
        if f.get("players"): con+=1
        for T in f.get("players") or []:
            tid=T["team"]["id"]; t=eq.get(tid,T["team"]); rival=next((k for k in eq if k!=tid),None)
            nm_eq,ab=AF_EQ.get(tid,(AF_NOMBRE.get(t.get("name"),t.get("name") or ""),cods.get(tid) or str(tid)))
            for x in T.get("players") or []:
                s=(x.get("statistics") or [{}])[0]; g=s.get("games") or {}; mins=g.get("minutes") or 0
                pid=x["player"]["id"]; tit=pid in pos_xi
                if not (tit or mins>0): continue
                pos=pos_xi.get(pid) or (g.get("position") or "M")[:1]
                r=P.setdefault(pid,dict(id=pid,n=(x["player"].get("name") or "").strip(),t=ab,tn=nm_eq,logo=t.get("logo") if SM_ESCUDOS else None,
                    pos=pos,ap=0,tit=0,min=0,g=0,as_=0,sh=0,sot=0,yc=0,rc=0,fc=0,fs=0,sv=0,gc=None,cs=None))
                if tit: r["pos"]=pos
                if g.get("number"): r["nu"]=g.get("number")   # número de playera (para "El jugador del día")
                nn=(x["player"].get("name") or "").strip()
                if len(nn)>len(r["n"]) and not nn.endswith("."): r["n"]=nn   # a veces viene "J. Paradela" y otras el nombre completo
                r["ap"]+=1; r["tit"]+=1 if tit else 0; r["min"]+=mins
                gl=s.get("goals") or {}; sh=s.get("shots") or {}; fo=s.get("fouls") or {}; ca=s.get("cards") or {}
                r["g"]+=gl.get("total") or 0; r["as_"]+=gl.get("assists") or 0; r["sv"]+=gl.get("saves") or 0
                r["sh"]+=sh.get("total") or 0; r["sot"]+=sh.get("on") or 0; r["fc"]+=fo.get("committed") or 0; r["fs"]+=fo.get("drawn") or 0
                r["yc"]+=ca.get("yellow") or 0; r["rc"]+=ca.get("red") or 0
                if tit and pos=="G":
                    rec=goles.get(rival,0); r["gc"]=(r["gc"] or 0)+rec; r["cs"]=(r["cs"] or 0)+(1 if rec==0 else 0)
    res=[]
    for r in P.values():
        if not r["n"]: continue
        r["as"]=r.pop("as_"); r["pg"]=r["pos"]; r["g90"]=round(r["g"]*90/r["min"],2) if r["min"]>=90 else None
        res.append(r)
    print(f"{nombre} (API-Football): {len(F)} partidos terminados, {con} con estadísticas por jugador, {len(res)} jugadores")
    # Goles esperados (23 nov 2026): con los mismos partidos, xG a favor y en contra de cada equipo (solo partidos que traen xG
    # de los dos lados). Sirve para la "tabla de la suerte" (goles reales contra los esperados) y para la previa de cada partido.
    X={}
    for f in D:
        st={}
        for T in f.get("statistics") or []:
            v=next((s.get("value") for s in T.get("statistics") or [] if s.get("type")=="expected_goals"),None)
            try: st[T["team"]["id"]]=float(v)
            except Exception: pass
        H,A=f["teams"]["home"],f["teams"]["away"]; g=f.get("goals") or {}
        if H["id"] not in st or A["id"] not in st or g.get("home") is None or g.get("away") is None: continue
        for t,yo,el,gf,gc in ((H,H["id"],A["id"],g["home"],g["away"]),(A,A["id"],H["id"],g["away"],g["home"])):
            nm,ab=AF_EQ.get(yo,(AF_NOMBRE.get(t.get("name"),t.get("name") or ""),(cods or {}).get(yo) or ""))
            r=X.setdefault(yo,[yo,nm,ab,0,0,0.0,0,0.0])
            r[3]+=1; r[4]+=gf; r[5]+=st[yo]; r[6]+=gc; r[7]+=st[el]
    AF_XG_ULT.clear(); AF_XG_ULT.update({k:[r[0],r[1],r[2],r[3],r[4],round(r[5],2),r[6],round(r[7],2)] for k,r in X.items()})
    try: AF_ONCE_ULT.clear(); AF_ONCE_ULT.update(af_once(D,cods))
    except Exception as ex: print(f"{nombre}: once de la jornada no se pudo:",repr(ex)[:150])
    if X: print(f"{nombre}: goles esperados de {len(X)} equipos")
    return res
AF_XG_ULT={}
AF_ONCE_ULT={}
# Once de la jornada (2 dic 2026): con las calificaciones de API-Football (1-10) de la última jornada regular terminada.
# Los mismos partidos que ya se piden para las estadísticas: cero consultas extra. Se prueba cada formación común y se queda
# la que suma más calificación; mínimo 45 minutos. El jugador de la jornada es el de mejor calificación (desempate: goles+asist.).
ONCE_FORM=[(4,3,3),(4,4,2),(3,4,3),(3,5,2),(4,5,1),(5,3,2)]
def af_once(D,cods):
    import re
    reg=[f for f in D if af_regular(f) and f.get("players")]
    if not reg: return {}
    # la jornada más reciente con al menos 6 partidos terminados (si la última va a medias entre semana, se usa la anterior)
    por_rd={}
    for f in reg: por_rd.setdefault((f.get("league") or {}).get("round"),[]).append(f)
    ok=[(max(f["fixture"]["timestamp"] for f in L),rd_,L) for rd_,L in por_rd.items() if len(L)>=6]
    if not ok: return {}
    _,rd,J=max(ok,key=lambda z:z[0]); ult=max(J,key=lambda f:f["fixture"]["timestamp"])
    C=[]
    for f in J:
        eq={f["teams"]["home"]["id"]:f["teams"]["home"],f["teams"]["away"]["id"]:f["teams"]["away"]}
        G={f["teams"]["home"]["id"]:(f.get("goals") or {}).get("home"),f["teams"]["away"]["id"]:(f.get("goals") or {}).get("away")}
        pos={}
        for L in f.get("lineups") or []:
            xi=L.get("startXI") or []; fil=[int(str(p["player"].get("grid")).split(":")[0]) for p in xi if p["player"].get("grid")]
            for p in xi:
                g=p["player"].get("grid")
                if g and fil: fl=int(str(g).split(":")[0]); pos[p["player"]["id"]]="G" if fl==1 else "D" if fl==2 else "F" if fl==max(fil) else "M"
        for T in f.get("players") or []:
            tid=T["team"]["id"]; t=eq.get(tid,T["team"]); riv=next((k for k in eq if k!=tid),None)
            nm,ab=AF_EQ.get(tid,(AF_NOMBRE.get(t.get("name"),t.get("name") or ""),(cods or {}).get(tid) or ""))
            for x in T.get("players") or []:
                st=(x.get("statistics") or [{}])[0]; g=st.get("games") or {}; m=g.get("minutes") or 0
                try: rt=float(g.get("rating"))
                except Exception: continue
                if m<45: continue
                pid=x["player"]["id"]; ps=pos.get(pid) or (g.get("position") or "M")[:1]
                gl=st.get("goals") or {}
                C.append(dict(id=pid,n=(x["player"].get("name") or "").strip(),t=ab,tn=nm,lg=t.get("logo"),p=ps,r=round(rt,1),g=gl.get("total") or 0,a=gl.get("assists") or 0,
                              sv=gl.get("saves") or 0,m=m,res=f"{G.get(tid)}-{G.get(riv)}" if G.get(tid) is not None else ""))
    if len(C)<30: return {}
    clave=lambda c:(c["r"],c["g"]+c["a"],c["m"])
    por={k:sorted([c for c in C if c["p"]==k],key=clave,reverse=True) for k in "GDMF"}
    mejor=None
    for d,m,f_ in ONCE_FORM:
        if len(por["G"])<1 or len(por["D"])<d or len(por["M"])<m or len(por["F"])<f_: continue
        xi=por["G"][:1]+por["D"][:d]+por["M"][:m]+por["F"][:f_]; tot=sum(c["r"] for c in xi)-(0 if (d,m,f_)==(4,3,3) else 0.6)   # 4-3-3 salvo que otra sea claramente mejor
        if not mejor or tot>mejor[0]: mejor=(tot,f"{d}-{m}-{f_}",xi)
    if not mejor: return {}
    mvp=max(C,key=clave)
    num=re.search(r"(\d+)\s*$",str(rd or "")); 
    return dict(rd=int(num.group(1)) if num else rd,pj=len(J),form=mejor[1],xi=mejor[2],mvp=mvp,
                top=sorted(C,key=clave,reverse=True)[:10],al=datetime.fromtimestamp(ult["fixture"]["timestamp"],ZoneInfo("America/Mexico_City")).date().isoformat())
# Ligas que ya salen de API-Football: clave en la página → (id en API-Football, nombre, ¿tiene Liguilla?)
AF_LIGAS={"mx":(262,"Liga MX",True),"eng":(39,"Premier League",False),"esp":(140,"La Liga",False),"ita":(135,"Serie A",False),
          "ger":(78,"Bundesliga",False),"fra":(61,"Ligue 1",False),"ucl":(2,"Champions League",False),"uel":(3,"Europa League",False),"uecl":(848,"Conference League",False),
          "por":(94,"Liga Portugal",False),"sau":(307,"Liga Saudí",False),"arg":(128,"Liga Argentina",True),"lib":(13,"Copa Libertadores",False),
          "lgc":(772,"Leagues Cup",False),"ccc":(16,"Concachampions",False),"fac":(45,"FA Cup",False),"efl":(48,"Carabao Cup",False),
          "cdr":(143,"Copa del Rey",False),"sup":(556,"Supercopa de España",False),"cit":(137,"Coppa Italia",False),"dfb":(81,"DFB-Pokal",False),
          "cdf":(66,"Coupe de France",False)}
AF_SIN_PREVIAS={"ucl","uel","uecl"}
ONCE_LIGAS=("mx","eng","esp","ita","ger","fra")   # once de la jornada (la Liga MX solo en jornadas regulares)   # sin rondas clasificatorias (todo lo de antes de la fase de liga)
AF_SIN_CLASIF={"fac","efl","cdr","sup","cit","dfb","cdf","ccc"}   # copas: sin rondas "Qualifying"/"Preliminary"
AF_ANUAL={"arg"}   # Apertura y Clausura en el mismo año (Liga MX: Clausura = año + 1)
# Las estadísticas de jugadores van en archivos aparte (docs/datos/jugadores_<liga>.json) que la página
# pide solo cuando abres la pestaña Jugadores, para no hacer pesada la página principal.
out['mxp']=[]; out['mx_logos']=[]
# Goleador del torneo actual de cada liga (para la portada "Hoy"): {liga:{n, eq, g, e}}; e = cuántos más tienen los mismos goles.
out['goleo']={}
def guarda_jugadores(nombre_archivo,filas):
    if AF_AGOTADO[0]: print("Sin pedidos de API-Football: se deja como estaba",nombre_archivo); return
    equipos={}
    for r in filas: equipos[r["t"]]=[r.pop("tn"),r.pop("logo")]
    clave=nombre_archivo[len('jugadores_'):-len('.json')]
    if '_' not in clave:   # solo el torneo actual (los pasados se llaman jugadores_mx_2025_Apertura.json)
        con=sorted([r for r in filas if (r.get("g") or 0)>0],key=lambda r:(-r["g"],r.get("min") or 0))
        if con:
            top=con[0]; out['goleo'][clave]=dict(n=top["n"],eq=(equipos.get(top["t"]) or [top["t"]])[0],g=top["g"],e=sum(1 for r in con[1:] if r["g"]==top["g"]),
                g2=(con[1]["g"] if len(con)>1 else 0),top=[[r["n"],r["g"]] for r in con[:5]])
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos',nombre_archivo),'w',encoding='utf-8') as f:
        json.dump({"t":datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="minutes"),"equipos":equipos,"filas":filas},f,ensure_ascii=False,separators=(",",":"))
if SMK:
    carpeta=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos'); os.makedirs(carpeta,exist_ok=True)
    for clave,(lid,nombre,lig) in SM_LIGAS.items():
        if AFK and clave in AF_LIGAS: continue   # ya sale de API-Football (abajo)
        try:
            ST,pasadas=sm_temporadas(lid)
            guarda_jugadores(f'jugadores_{clave}.json',sm_player_stats(lid,nombre,lig,ST))
            # Temporadas pasadas: se calculan una sola vez (ya no cambian) y se guardan en su propio archivo.
            # En Liga MX y Argentina, un archivo por torneo (Apertura / Clausura); la temporada actual también
            # puede tener un torneo ya terminado (p. ej. el Apertura cuando va el Clausura).
            for T in [ST]+pasadas:
                if lig:
                    fases=[st for st in (sm(f"seasons/{T['id']}",include="stages")["data"].get("stages") or []) if st.get("type_id")==223 and (st.get("name") or "").split(" ")[0] in ("Apertura","Clausura")]
                    for st in fases:
                        if st.get("is_current") or not st.get("starting_at") or st["starting_at"]>date.today().isoformat(): continue
                        arch=f'jugadores_{clave}_{T["id"]}_{st["id"]}.json'
                        if os.path.exists(os.path.join(carpeta,arch)): continue
                        try: guarda_jugadores(arch,sm_player_stats(lid,f"{nombre} {st['name']} {str(st['starting_at'])[:4]}",lig,T,st["id"]))
                        except Exception as ex: print(f"{nombre} {st['name']}: no se pudo:",ex)
                elif T is not ST:
                    arch=f'jugadores_{clave}_{T["id"]}.json'
                    if os.path.exists(os.path.join(carpeta,arch)): continue
                    guarda_jugadores(arch,sm_player_stats(lid,f"{nombre} {T.get('name')}",lig,T))
        except Exception as ex:
            print(f"{nombre} (Sportmonks): no se pudieron obtener estadísticas de jugadores:",ex)
else:
    print("Sportmonks: falta el secret SPORTMONKS_KEY; las estadísticas de jugadores de fútbol no se actualizan")
if AFK:
    carpeta=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos'); os.makedirs(carpeta,exist_ok=True)
    AF_FX={}   # partidos de la temporada actual por liga (para los partidos de la semana de la portada)
    AF_XG={}   # goles esperados por liga → docs/datos/xg.json
    AF_ONCE={}  # once de la jornada por liga → docs/datos/once.json
    for clave,(lid,nombre,lig) in AF_LIGAS.items():
        try:
            L=(af("leagues",id=lid) or [{}])[0]
            años=sorted([s["year"] for s in L.get("seasons") or []],reverse=True)
            actual=next((s["year"] for s in L.get("seasons") or [] if s.get("current")),años[0] if años else None)
            if actual is None: print(f"{nombre} (API-Football): sin temporadas"); continue
            F=af_marca_torneos(af("fixtures",league=lid,season=actual,timezone="America/Mexico_City"))
            torneo=af_torneo_actual(F) if lig else None
            AF_FX[clave]=(F,torneo)
            cods=af_codigos(lid,actual); sp=clave in AF_SIN_PREVIAS; sc=clave in AF_SIN_CLASIF
            AF_XG_ULT.clear()
            _JS=af_player_stats(lid,f"{nombre} {torneo or actual}",F,torneo,cods,sp,sc)
            if clave=="mx" and not AF_AGOTADO[0]:   # antes de guardar: guarda_jugadores le quita el nombre del equipo a cada fila
                try: jugador_del_dia_datos(lid,actual,_JS)
                except Exception as ex: print("Jugador del día: no se pudo",repr(ex)[:150])
            if clave in JD_EU and not AF_AGOTADO[0]: JD_EU_FILAS[clave]=(lid,actual,[dict(r) for r in _JS])
            guarda_jugadores(f'jugadores_{clave}.json',_JS)
            if AF_XG_ULT: AF_XG[clave]=dict(n=nombre,s=actual,tor=torneo,eq=list(AF_XG_ULT.values()))
            if AF_ONCE_ULT and clave in ONCE_LIGAS: AF_ONCE[clave]=dict(n=nombre,**AF_ONCE_ULT)
            # Torneos y temporadas pasadas: una sola vez (ya no cambian), cada uno en su archivo.
            # Liga MX: jugadores_mx_<temporada>_<Apertura|Clausura>.json (temporada 2025 = Apertura 2025 + Clausura 2026)
            for año in [a for a in años if a<=actual][:3]:
                Fa=None
                for t in (("Apertura","Clausura") if lig else (None,)):
                    if año==actual and (t==torneo or not lig): continue
                    arch=f'jugadores_{clave}_{año}_{t}.json' if t else f'jugadores_{clave}_{año}.json'
                    if os.path.exists(os.path.join(carpeta,arch)): continue
                    if Fa is None:
                        Fa=F if año==actual else af_marca_torneos(af("fixtures",league=lid,season=año,timezone="America/Mexico_City"))
                        ca=cods if año==actual else af_codigos(lid,año)
                    if t and not any(af_torneo(f)==t and (f["fixture"].get("status") or {}).get("short") in AF_FIN for f in Fa): continue
                    try: guarda_jugadores(arch,af_player_stats(lid,f"{nombre} {t or ''} {año+1 if t=='Clausura' and clave not in AF_ANUAL else año}".replace("  "," "),Fa,t,ca,sp,sc))
                    except Exception as ex: print(f"{nombre} {t or año}: no se pudo:",ex)
        except Exception as ex:
            print(f"{nombre} (API-Football): no se pudieron obtener estadísticas de jugadores:",ex)
    if len(JD_EU_FILAS)>=3:
        try: jd_europa()
        except Exception as ex: print("Jugador del día eu: no se pudo",repr(ex)[:150])
    # Once de la jornada (2 dic 2026): docs/datos/once.json = {t, L: {clave: {n, rd, pj, form, xi, mvp, top, al}}}
    if AF_ONCE:
        try:
            with open(os.path.join(carpeta,'once.json'),'w',encoding='utf-8') as _f: json.dump(dict(t=datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="minutes"),L=AF_ONCE),_f,ensure_ascii=False,separators=(",",":"))
            print("Once de la jornada:",{k:f"J{v['rd']} {v['form']} · {v['mvp']['n']} {v['mvp']['r']}" for k,v in AF_ONCE.items()})
        except Exception as ex: print("Once de la jornada: no se guardó:",ex)
    # Goles esperados (23 nov 2026): docs/datos/xg.json = {clave: {n, s, tor, eq: [[id, nombre, abrev, pj, gf, xgf, gc, xgc]]}}
    if AF_XG:
        try:
            with open(os.path.join(carpeta,'xg.json'),'w',encoding='utf-8') as _f: json.dump(dict(t=datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="minutes"),L=AF_XG),_f,ensure_ascii=False,separators=(",",":"))
            print(f"Goles esperados: {len(AF_XG)} ligas ({', '.join(AF_XG)})")
        except Exception as ex: print("Goles esperados: no se guardó xg.json:",ex)
    # ---------- Selecciones (28 oct 2026) ----------
    # Competencias de selecciones mayores que se muestran en la página cuando están activas: su temporada actual empieza
    # en los próximos 45 días o terminó hace menos de 21. out['inter_on'] = {clave: temporada}. Solo una llamada por torneo.
    INTER={"unl":5,"cnl":536,"ami":10,"wcqcon":31,"wcqsud":34,"wcqeur":32,"wcqafr":29,"wcqasi":30,"wcqofc":33,"wcqrep":37,
           "oro":22,"cam":9,"eur":4,"can":6,"asi":7}
    out['inter_on']={}
    try:
        _hoyd=date.today()
        for k,lid in INTER.items():
            try:
                L=(af("leagues",id=lid) or [{}])[0]
                S=next((x for x in L.get("seasons") or [] if x.get("current")),None)
                if not S or not S.get("start") or not S.get("end"): continue
                ini=date.fromisoformat(S["start"]); fin=date.fromisoformat(S["end"])
                if ini<=_hoyd+timedelta(days=45) and fin>=_hoyd-timedelta(days=21): out['inter_on'][k]=S["year"]
            except Exception as ex: print(f"Selecciones {k}: no se pudo revisar:",ex)
        print("Selecciones activas:",out['inter_on'])
    except Exception as ex: print("Selecciones: no se pudieron revisar:",ex)
    # ---------- Partidos de la semana (portada, 6 oct 2026) ----------
    # Uno de Liga MX y uno del resto del mundo por semana (lunes a domingo, hora de México), con un "índice de interés":
    #   arrastre de cada equipo en México (3/2/1) + clásico (+4) + partido parejo en la tabla (hasta +1) + los dos arriba
    #   (+1) + Champions/Libertadores (+1 fase de liga, +2 eliminación directa).
    # Se escoge el lunes y se CONGELA toda la semana (docs/datos/semana.json), para que la votación no cambie de partido.
    # Las listas se pueden ampliar en ranking.json: "fama": {"nombre en API-Football": 3}, "clasicos": [["A","B","Nombre"]].
    try:
        import unicodedata as _ud, re
        _nrm=lambda x:_ud.normalize("NFKD",str(x or "")).encode("ascii","ignore").decode().lower().strip()
        SEM_FAMA={"club america":3,"guadalajara chivas":3,"cruz azul":3,"u.n.a.m. - pumas":3,"tigres uanl":3,"monterrey":3,
            "toluca":2,"cf pachuca":2,"leon":2,"santos laguna":2,"atlas":2,
            "real madrid":3,"barcelona":3,"manchester united":3,"liverpool":3,"manchester city":3,"arsenal":3,"chelsea":3,
            "bayern munchen":3,"paris saint germain":3,"juventus":3,"inter":3,"ac milan":3,"boca juniors":3,"river plate":3,
            "atletico madrid":2,"tottenham":2,"borussia dortmund":2,"napoli":2,"as roma":2,"lazio":2,"marseille":2,"benfica":2,
            "fc porto":2,"sporting cp":2,"newcastle":2,"bayer leverkusen":2,"al-hilal saudi fc":2,"al-nassr":2,"flamengo":2,"palmeiras":2,
            "aston villa":1,"everton":1,"real betis":1,"sevilla":1,"athletic club":1,"atalanta":1,"independiente":1,"racing club":1,"san lorenzo":1,"los angeles fc":1,"inter miami":1}
        SEM_CLAS=[("club america","guadalajara chivas","Clásico Nacional"),("club america","cruz azul","Clásico Joven"),("club america","u.n.a.m. - pumas","Clásico Capitalino"),
            ("tigres uanl","monterrey","Clásico Regio"),("atlas","guadalajara chivas","Clásico Tapatío"),("cruz azul","u.n.a.m. - pumas","Clásico de la CDMX"),
            ("real madrid","barcelona","El Clásico"),("river plate","boca juniors","Superclásico"),("manchester united","manchester city","Derbi de Manchester"),
            ("arsenal","tottenham","Derbi del norte de Londres"),("liverpool","everton","Derbi de Merseyside"),("liverpool","manchester united","Clásico inglés"),
            ("inter","ac milan","Derbi de Milán"),("bayern munchen","borussia dortmund","Der Klassiker"),("paris saint germain","marseille","Le Classique"),
            ("as roma","lazio","Derbi de Roma"),("atletico madrid","real madrid","Derbi madrileño"),("benfica","fc porto","O Clássico"),("juventus","inter","Derbi de Italia")]
        _R=json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)),'ranking.json'),encoding='utf-8')) if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)),'ranking.json')) else {}
        for k,v in ((_R.get('fama') or {}).items()): SEM_FAMA[_nrm(k)]=v
        for c in (_R.get('clasicos') or []): SEM_CLAS.append((_nrm(c[0]),_nrm(c[1]),c[2]))
        CLAS={frozenset((a,b)):n for a,b,n in SEM_CLAS}
        _ahora=datetime.now(ZoneInfo("America/Mexico_City")); _lun=(_ahora-timedelta(days=_ahora.weekday())).date()
        _t0=datetime.combine(_lun,datetime.min.time(),ZoneInfo("America/Mexico_City")).timestamp(); _t1=_t0+7*86400
        _fin=lambda f:(f.get("fixture") or {}).get("status",{}).get("short") in ("FT","AET","PEN")
        def _tabla(F,torneo):
            T={}
            for f in F:
                if not _fin(f) or not af_regular(f) or (torneo and af_torneo(f)!=torneo): continue
                for s_,o_ in (("home","away"),("away","home")):
                    t=f["teams"][s_]; g=f["goals"][s_]; go=f["goals"][o_]; x=T.setdefault(t["id"],[0,0,0])
                    x[0]+=3 if g>go else 1 if g==go else 0; x[1]+=g-go; x[2]+=g
            orden=sorted(T,key=lambda i:(-T[i][0],-T[i][1],-T[i][2]))
            return {i:(n+1,T[i][0]) for n,i in enumerate(orden)}
        def _forma(F,tid,antes):
            L=[f for f in F if _fin(f) and f["fixture"]["timestamp"]<antes and tid in (f["teams"]["home"]["id"],f["teams"]["away"]["id"])]
            L.sort(key=lambda f:f["fixture"]["timestamp"]); r=[]
            for f in L[-5:]:
                cas=f["teams"]["home"]["id"]==tid; g=f["goals"]["home" if cas else "away"]; go=f["goals"]["away" if cas else "home"]
                r.append("G" if g>go else "E" if g==go else "P")
            return r
        def _fila(f,k):
            fx=f["fixture"]; st=fx.get("status") or {}; v=fx.get("venue") or {}; H=f["teams"]["home"]; A=f["teams"]["away"]; G=f.get("goals") or {}; P=(f.get("score") or {}).get("penalty") or {}
            return [fx["id"],fx["timestamp"],st.get("short") or "",st.get("elapsed"),v.get("name") or "",v.get("city") or "",k,str(f["league"].get("round") or ""),
                    H["id"],H["name"],A["id"],A["name"],G.get("home"),G.get("away"),P.get("home"),P.get("away")]
        cand={"mx":[],"mundo":[]}
        for k,(F,torneo) in AF_FX.items():
            tab={} if k in ("ucl","uel","uecl","lib","ccc","lgc","fac","efl","cdr","sup","cit","dfb","cdf") else _tabla(F,torneo)   # copas: sin tabla
            for f in F:
                ts=f["fixture"]["timestamp"]; rd=str(f["league"].get("round") or "")
                if not (_t0<=ts<_t1) or re.search(r"qualif|prelim",rd,re.I) or (f["fixture"].get("status") or {}).get("short") in ("PST","CANC","ABD"): continue
                if k in AF_SIN_PREVIAS and re.fullmatch(r"play-?offs?",rd.strip(),re.I): continue
                h=f["teams"]["home"]; a=f["teams"]["away"]; nh=_nrm(h["name"]); na=_nrm(a["name"])
                sc=SEM_FAMA.get(nh,0)+SEM_FAMA.get(na,0); cl=CLAS.get(frozenset((nh,na)),"")
                if cl: sc+=4
                ph=tab.get(h["id"]); pa=tab.get(a["id"])
                if ph and pa:
                    sc+=1-min(abs(ph[1]-pa[1]),12)/12
                    if ph[0]<=4 and pa[0]<=4: sc+=1
                if k in ("ucl","uel","uecl","lib"): sc+=1 if re.search(r"league|group|fase",rd,re.I) else 2
                cand["mx" if k=="mx" else "mundo"].append((sc,ts,f,k,cl,ph,pa))
        prev={}
        _sem=os.path.join(carpeta,'semana.json')
        if os.path.exists(_sem):
            try: prev=json.load(open(_sem,encoding='utf-8'))
            except Exception: prev={}
        out['semana']={"lunes":_lun.isoformat()}
        for slot,L in cand.items():
            if not L: continue
            fijo=(prev.get(slot) or {}).get("id") if prev.get("lunes")==_lun.isoformat() else None
            elegido=next((c for c in L if c[2]["fixture"]["id"]==fijo),None) or max(L,key=lambda c:(c[0],-abs(c[1]-(_t0+5.5*86400))))
            sc,ts,f,k,cl,ph,pa=elegido; F=AF_FX[k][0]
            out['semana'][slot]=dict(id=f["fixture"]["id"],k=k,row=_fila(f,k),badge=cl,
                lt=f"{ph[0]}º · {ph[1]} pts" if ph else "",vt=f"{pa[0]}º · {pa[1]} pts" if pa else "",
                fl=_forma(F,f["teams"]["home"]["id"],ts),fv=_forma(F,f["teams"]["away"]["id"],ts),i=round(sc,2))
            print(f"Partido de la semana ({slot}): {f['teams']['home']['name']} vs {f['teams']['away']['name']} (índice {sc:.1f}{', '+cl if cl else ''}{', congelado' if fijo else ''})")
    except Exception as ex:
        print("Partidos de la semana: no se pudieron escoger:",ex); out['semana']=out.get('semana') or {}
    # Portada "Hoy" (5 oct 2026): partidos de ayer, hoy y los 2 días siguientes (fecha de México) de las competencias del
    # sitio y de la Selección (equipo 16 de API-Football, en cualquier torneo). Un pedido por día: fixtures?date= trae
    # todos los partidos del mundo y aquí se quedan solo los nuestros, así la página no descarga nada extra.
    # Formato corto por partido (la página lo vuelve a armar como API-Football):
    #   [id, timestamp, estado, minuto, estadio, ciudad, liga, ronda, id local, local, id visita, visita, goles L, goles V, penales L, penales V]
    #   (los goles hacen falta porque a las 7 am algunos partidos de Europa ya empezaron o terminaron)
    # Escudos: https://media.api-sports.io/football/teams/<id>.png (se arma en la página).
    out['hoy']={}
    try:
        import re as _re
        AF_CLAVE={lid:k for k,(lid,_n,_l) in AF_LIGAS.items()}
        for _k in (out.get('inter_on') or {}): AF_CLAVE[INTER[_k]]=_k   # selecciones activas (28 oct 2026)
        _juv=_re.compile(r"\bU-?\d{2}\b|olymp|women",_re.I)
        _hoy=datetime.now(ZoneInfo("America/Mexico_City")).date()
        for _i in range(-1,3):   # ayer (resultados), hoy y los 2 días siguientes
            _d=(_hoy+timedelta(days=_i)).isoformat(); _f=[]
            for f in af("fixtures",date=_d,timezone="America/Mexico_City"):
                lg=f.get("league") or {}; T=f.get("teams") or {}; H=T.get("home") or {}; A=T.get("away") or {}
                k=("sel" if 16 in (H.get("id"),A.get("id")) else None) or AF_CLAVE.get(lg.get("id"))   # México siempre como "Selección"
                if not k: continue
                if k=="ami" and (_juv.search(H.get("name") or "") or _juv.search(A.get("name") or "")): continue   # solo selecciones mayores
                rd=str(lg.get("round") or "").strip()
                if _re.search(r"qualif|prelim",rd,_re.I): continue                         # rondas previas (como en la página)
                if k in AF_SIN_PREVIAS and _re.fullmatch(r"play-?offs?",rd,_re.I): continue          # play-off previo de agosto
                fx=f.get("fixture") or {}; st=fx.get("status") or {}; v=fx.get("venue") or {}; G=f.get("goals") or {}; P=(f.get("score") or {}).get("penalty") or {}
                _f.append([fx.get("id"),fx.get("timestamp"),st.get("short") or "",st.get("elapsed"),v.get("name") or "",v.get("city") or "",
                           k,rd,H.get("id"),H.get("name") or "",A.get("id"),A.get("name") or "",G.get("home"),G.get("away"),P.get("home"),P.get("away")])
            out['hoy'][_d]=sorted(_f,key=lambda r:(r[1] or 0,r[0] or 0))
        print("Hoy: "+", ".join(f"{d} {len(v)} partidos" for d,v in out['hoy'].items()))
    except Exception as ex:
        print("Hoy: no se pudieron obtener los partidos de los próximos días:",ex)
    # Plantel de la Selección = ÚLTIMA CONVOCATORIA (8 oct 2026). players/squads trae la lista del Mundial, así que se
    # arma con las alineaciones (titulares + banca) de los partidos de la última fecha FIFA ya jugada: el último partido
    # terminado de México y los que jugó en los 10 días anteriores. Edad: players?id=&season=. Club actual: último
    # traspaso (transfers?player=); si no hay, el equipo con más partidos en la temporada (sin selecciones).
    # Formato: out['sel_plantel']=[{id, n, pos (G/D/M/F), num, edad, club:{id,n,logo}}]
    #          out['sel_conv']=[{fecha, rival, gm, gr}] (los partidos de esa convocatoria, del más viejo al más nuevo)
    out['sel_plantel']=[]; out['sel_conv']=[]
    try:
        import re as _re
        _inter=_re.compile(r"friendl|world cup|nations league|gold cup|copa am|qualif|olympic|confederations|u-?2\d|u-?1\d",_re.I)
        _hoyd=datetime.now(ZoneInfo("America/Mexico_City")).date(); _ano=_hoyd.year
        _fx=[f for f in af("fixtures",team=16,last=6,timezone="America/Mexico_City")
             if ((f.get("fixture") or {}).get("status") or {}).get("short") in ("FT","AET","PEN")]
        _fx.sort(key=lambda f:f["fixture"]["date"])
        if _fx:
            _ult=datetime.fromisoformat(_fx[-1]["fixture"]["date"]).date()
            _vent=[f for f in _fx if (_ult-datetime.fromisoformat(f["fixture"]["date"]).date()).days<=10]
            _J={}
            for f in af("fixtures",ids="-".join(str(f["fixture"]["id"]) for f in _vent),timezone="America/Mexico_City"):
                for L in f.get("lineups") or []:
                    if (L.get("team") or {}).get("id")!=16: continue
                    for x in (L.get("startXI") or [])+(L.get("substitutes") or []):
                        pl=x.get("player") or {}
                        if pl.get("id"): _J.setdefault(pl["id"],dict(id=pl["id"],n=pl.get("name") or "",pos=pl.get("pos") or "M",num=pl.get("number"),edad=None,club=None))
            for f in _vent:
                T=f["teams"]; G=f["goals"]; loc=T["home"]["id"]==16
                out['sel_conv'].append(dict(fecha=f["fixture"]["date"][:10],rival=(T["away"] if loc else T["home"]).get("name") or "",
                                            gm=G["home"] if loc else G["away"],gr=G["away"] if loc else G["home"]))
            def _club(pid,R):
                try:
                    mov=[]
                    for j in af("transfers",player=pid):
                        for m in j.get("transfers") or []:
                            tin=(m.get("teams") or {}).get("in") or {}
                            if str(m.get("date") or "")[:10]<=_hoyd.isoformat() and tin.get("id") and tin.get("id")!=16 and not _inter.search(tin.get("name") or ""):
                                mov.append((str(m.get("date"))[:10],tin))
                    # Solo se cree el traspaso si el jugador tiene partidos con ese equipo esta temporada: API-Football a
                    # veces apunta a otro club del mismo nombre (Romo, Sandoval y Camberos salían en el CD Guadalajara de España)
                    ids_temp={(st.get("team") or {}).get("id") for st in ((R[0].get("statistics") if R else None) or [])}
                    if mov:
                        t=max(mov,key=lambda x:x[0])[1]
                        if t.get("id") in ids_temp: return dict(id=t.get("id"),n=AF_EQ.get(t.get("id"),(t.get("name"),))[0] or t.get("name"),logo=t.get("logo"))
                except Exception: pass
                mejor=None
                for st in ((R[0].get("statistics") if R else None) or []):
                    t=st.get("team") or {}; lg=st.get("league") or {}
                    if t.get("id")==16 or lg.get("country")=="World" or _inter.search(f"{lg.get('name') or ''} {t.get('name') or ''}"): continue
                    ap=(st.get("games") or {}).get("appearences") or 0
                    if mejor is None or ap>mejor[0]: mejor=(ap,t)
                if mejor: t=mejor[1]; return dict(id=t.get("id"),n=AF_EQ.get(t.get("id"),(t.get("name"),))[0] or t.get("name"),logo=t.get("logo"))
                return None
            for J in _J.values():
                try: R=af("players",id=J["id"],season=_ano) or af("players",id=J["id"],season=_ano-1)
                except Exception: R=[]
                if R:
                    J["edad"]=(R[0].get("player") or {}).get("age")
                    J["n"]=(R[0].get("player") or {}).get("name") or J["n"]   # las alineaciones traen los nombres sin acentos
                J["club"]=_club(J["id"],R)
                out['sel_plantel'].append(J)
        print(f"Plantel de la Selección (última convocatoria): {len(out['sel_plantel'])} jugadores, partidos: "
              +", ".join(f"{c['fecha']} vs {c['rival']} {c['gm']}-{c['gr']}" for c in out['sel_conv']))
    except Exception as ex:
        print("Plantel de la Selección: no se pudo obtener (la página usa el de ESPN):",ex)
    # Videos oficiales de YouTube (29 oct 2026): resúmenes de los canales oficiales → docs/datos/videos.json (videos.py)
    try:
        from videos import generar as _videos
        _rv=os.path.join(aqui,'docs','datos','videos.json'); _V=_videos(_rv)
        if _V.get("v") or not os.path.exists(_rv): json.dump(_V,open(_rv,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
        print(f"Videos: {len(_V.get('v') or [])} resúmenes de {len(_V.get('can') or {})} canales")
    except Exception as ex: _pz_err("Videos de YouTube",ex)
    # "Lo último" (7 oct 2026): titulares cortos de la semana armados con nuestros datos (noticias.py):
    # lesiones y suspensiones de Europa, rachas, goleadas, tripletes, expulsados, fichajes de la Liga MX y lesiones de la NFL.
    try:
        from noticias import generar as _noticias
        _prop={x['n']:x.get('own') or 0 for x in out.get('fantasy',[])}
        out['noticias']=_noticias(af,_prop,sched=out.get('sched'))
        # Notas de goles esperados (23 nov 2026): el equipo con más suerte (o mala suerte) de la Liga MX y de Europa
        try:
            _xgn=[]
            for _grupo in (("mx",),("eng","esp","ita","ger","fra")):
                _c=[]
                for _k in _grupo:
                    for r in ((AF_XG.get(_k) or {}).get("eq") or []):
                        if r[3]>=8: _c.append((r[4]-r[5],_k,r))
                if not _c: continue
                _d,_k,r=max(_c,key=lambda x:abs(x[0]))
                if abs(_d)<3: continue
                _nl={"mx":"la Liga MX","eng":"la Premier","esp":"LaLiga","ita":"la Serie A","ger":"la Bundesliga","fra":"la Ligue 1"}[_k]
                _ab=round(abs(_d),1); _ab=int(_ab) if _ab==int(_ab) else _ab
                _tit=(f"{r[1]}, el más suertudo de {_nl}: lleva {_ab} goles más de los que merecía" if _d>0 else f"{r[1]}, el más salado de {_nl}: lleva {_ab} goles menos de los que merecía")
                _xgn.append(dict(tipo="xg",liga=_k,eq=r[1],t=datetime.now(ZoneInfo("America/Mexico_City")).isoformat(timespec="minutes"),tit=_tit,
                    det=f"{r[4]} goles con {round(r[5],1)} de goles esperados (xG) en {r[3]} partidos · recibió {r[6]} con {round(r[7],1)} esperados",peso=12.5,tid=r[0]))
            out['noticias']=sorted(out['noticias']+_xgn,key=lambda n:-n.get('peso',0))
            if _xgn: print("Lo último: notas de goles esperados →",len(_xgn))
        except Exception as ex: print("Lo último: notas de goles esperados:",ex)
        print(f"Lo último: {len(out['noticias'])} notas ("+", ".join(f"{t} {sum(1 for n in out['noticias'] if n['tipo']==t)}" for t in ("lesion","suspension","racha","goles","fichaje","tecnico"))+")")
    except Exception as ex:
        out['noticias']=[]; print("Lo último: no se pudieron armar las notas:",ex)
    # "Mis equipos" (8 oct 2026): equipos de cada liga para elegir favoritos: {liga: [[id, nombre]]}
    out['fav_eq']={k:AF_EQUIPOS[lid] for k,(lid,_n,_l) in AF_LIGAS.items() if k in ("mx","eng","esp","ita","ger","fra","por","arg","sau") and AF_EQUIPOS.get(lid)}
    print("Mis equipos: "+", ".join(f"{k} {len(v)}" for k,v in out['fav_eq'].items()))
    # "Mis equipos" parte 2: para cada equipo elegible, su próximo partido (en cualquier competencia del sitio), sus
    # últimos 5 resultados y su lugar en la tabla. out['eq_info'] = {id: {"p":[fixture, timestamp, liga, id rival, rival,
    # local 1/0] | null, "f":"GGEPG" (viejo → nuevo), "pos":lugar, "pts":puntos, "lg":liga}}. México (16) aparte.
    try:
        _vivo={"NS","TBD","1H","HT","2H","ET","BT","P","LIVE","INT"}
        _fin2=lambda f:((f.get("fixture") or {}).get("status") or {}).get("short") in ("FT","AET","PEN")
        _nom=lambda t,k:(AF_EQ.get(t.get("id"),(None,))[0] if k=="mx" else None) or AF_NOMBRE.get(t.get("name"),t.get("name") or "")
        _ids={i for v in out['fav_eq'].values() for i,_n in v}
        _lg_de={i:k for k,v in out['fav_eq'].items() for i,_n in v}
        _ahora_ts=time.time(); _prox={}; _res={}
        def _mira(k,f):
            fx=f["fixture"]; st=(fx.get("status") or {}).get("short"); ts=fx.get("timestamp") or 0
            for lado,otro in (("home","away"),("away","home")):
                tid=f["teams"][lado]["id"]
                if tid not in _ids: continue
                if st in _vivo and ts>_ahora_ts-4*3600:
                    if tid not in _prox or ts<_prox[tid][1]:
                        _prox[tid]=[fx["id"],ts,k,f["teams"][otro]["id"],_nom(f["teams"][otro],k),1 if lado=="home" else 0]
                elif _fin2(f):
                    g,go=f["goals"][lado],f["goals"][otro]
                    if g is not None and go is not None: _res.setdefault(tid,{})[fx["id"]]=(ts,"G" if g>go else "E" if g==go else "P")
        for k,(F,_t) in AF_FX.items():
            for f in F: _mira(k,f)
        _ids.add(16); _lg_de[16]="sel"
        try:
            for f in af("fixtures",team=16,next=2,timezone="America/Mexico_City")+af("fixtures",team=16,last=5,timezone="America/Mexico_City"): _mira("sel",f)
        except Exception as ex: print("Mis equipos: no se pudieron leer los partidos de México:",ex)
        _tab={}
        for k in out['fav_eq']:
            F,t=AF_FX.get(k,([],None)); T={}
            for f in F:
                if not _fin2(f) or not af_regular(f) or (t and af_torneo(f)!=t): continue
                for s_,o_ in (("home","away"),("away","home")):
                    x=T.setdefault(f["teams"][s_]["id"],[0,0,0]); g=f["goals"][s_]; go=f["goals"][o_]
                    x[0]+=3 if g>go else 1 if g==go else 0; x[1]+=g-go; x[2]+=g
            for n,i in enumerate(sorted(T,key=lambda i:(-T[i][0],-T[i][1],-T[i][2]))): _tab[i]=(n+1,T[i][0])
        out['eq_info']={}
        for i in _ids:
            r=[v[1] for v in sorted((_res.get(i) or {}).values())][-5:]
            out['eq_info'][i]=dict(p=_prox.get(i),f="".join(r),pos=(_tab.get(i) or (None,None))[0],pts=(_tab.get(i) or (None,None))[1],lg=_lg_de.get(i))
        print(f"Mis equipos: datos de {len(out['eq_info'])} equipos ({sum(1 for v in out['eq_info'].values() if v['p'])} con próximo partido)")
    except Exception as ex:
        out['eq_info']={}; print("Mis equipos: no se pudieron armar los datos de los equipos:",ex)
    # Bota de Oro (8 oct 2026): goleadores de las ~55 primeras divisiones de Europa con su factor (bota.py)
    try:
        from bota import bota as _bota
        out['bota']=_bota(af,out.get('sel_plantel'))
    except Exception as ex:
        out['bota']={}; print("Bota de Oro: no se pudo armar:",ex)
    print("Goleadores (portada): "+", ".join(f"{k} {v['n']} {v['g']}" for k,v in out['goleo'].items()))
    print(f"API-Football: {AF_USADOS[0]} pedidos en esta corrida y {AF_DE_CACHE[0]} de la caché (el plan Pro deja 7,500 al día)")
else:
    out['hoy']={}
    try:   # sin API-Football: "Lo último" solo con la NFL
        from noticias import generar as _noticias
        out['noticias']=_noticias(None,{x['n']:x.get('own') or 0 for x in out.get('fantasy',[])},sched=out.get('sched'))
    except Exception as ex: out['noticias']=[]
    print("API-Football: falta el secret API_FOOTBALL_KEY; Liga MX sigue con Sportmonks para las estadísticas de jugadores")
# ---------- Postemporada NFL, si la temporada terminara hoy ----------
# Sigue el orden oficial de desempate de la NFL (nfl.com/standings/tie-breaking-procedures):
# cabeza a cabeza → récord de división (empates de división) o de conferencia (comodines) → rivales en
# común (mín. 4 partidos) → récord de conferencia (empates de división) → fuerza de victoria → fuerza de
# calendario → diferencia de puntos. Se omiten, por ser extremadamente raro que se necesiten y requerir
# datos que no se calculan aquí, los últimos pasos oficiales: clasificación combinada de puntos anotados
# y recibidos, diferencia de touchdowns y volado. En un empate a 3+ equipos, la regla oficial reevalúa
# desde el paso 1 en cuanto quedan solo 2 con la misma marca; aquí se hace lo mismo.
def nfl_seeds():
    conf=teams['team_conf'].to_dict(); div=teams['team_division'].to_dict()
    g2=gm.copy(); g2['t_conf']=g2.tm.map(conf); g2['t_div']=g2.tm.map(div)
    g2['o_conf']=g2.opp.map(conf); g2['o_div']=g2.opp.map(div)
    PCT=rec_t.set_index('tm').pct.to_dict()
    def pct_of(rows):
        n=len(rows)
        return None if n==0 else (rows.w.sum()+0.5*rows.tie.sum())/n
    def h2h(a,b):
        rows=g2[(g2.tm==a)&(g2.opp==b)]
        return pct_of(rows)
    def div_pct(t): return pct_of(g2[(g2.tm==t)&(g2.t_div==g2.o_div)])
    def conf_pct(t): return pct_of(g2[(g2.tm==t)&(g2.t_conf==g2.o_conf)])
    def common_pct(t,opps):
        rows=g2[(g2.tm==t)&(g2.opp.isin(opps))]
        return pct_of(rows) if len(rows)>=4 else None
    def sov(t):
        rows=g2[(g2.tm==t)&(g2.w==1)]
        return np.mean([PCT.get(o,0) for o in rows.opp]) if len(rows) else None
    def sos(t):
        rows=g2[g2.tm==t]
        return np.mean([PCT.get(o,0) for o in rows.opp]) if len(rows) else None
    def diff(t):
        r=rec_t.set_index('tm').loc[t]; return r.pf-r.pa
    def h2h_group(group):
        # Solo cuenta si TODOS los equipos del grupo se han enfrentado entre sí (barrida/round-robin).
        need=[(a,b) for i,a in enumerate(group) for b in group[i+1:]]
        if any(g2[(g2.tm==a)&(g2.opp==b)].empty for a,b in need): return {t:None for t in group}
        return {t:pct_of(g2[(g2.tm==t)&(g2.opp.isin([x for x in group if x!=t]))]) for t in group}
    def common_group(group):
        opp_sets=[set(g2[g2.tm==t].opp) for t in group]
        common=set.intersection(*opp_sets) if opp_sets else set()
        return {t:common_pct(t,common) for t in group}
    def resolve(group,division_tie):
        # Ordena TODO el grupo empatado, no solo escoge un ganador: en cada paso separa al subgrupo que
        # va mejor (y lo sigue afinando entre sí desde el paso 1, como marca la regla oficial), ordena por
        # su cuenta al resto, y los concatena. Si el empate sigue hasta el final, deja el orden en que venía
        # (equivalente al volado oficial, el único paso que no se reproduce aquí).
        if len(group)<=1: return list(group)
        steps=[('h2h',h2h_group)]
        if division_tie: steps.append(('div',lambda grp:{t:div_pct(t) for t in grp}))
        steps.append(('common',common_group))
        steps.append(('conf',lambda grp:{t:conf_pct(t) for t in grp}))
        steps+= [('sov',lambda grp:{t:sov(t) for t in grp}),('sos',lambda grp:{t:sos(t) for t in grp}),('diff',lambda grp:{t:diff(t) for t in grp})]
        for name,fn in steps:
            vals=fn(group)
            if any(v is None for v in vals.values()): continue
            mx=max(vals.values()); top=[t for t in group if abs(vals[t]-mx)<1e-9]
            if 0<len(top)<len(group):
                rest=[t for t in group if t not in top]
                return resolve(top,division_tie)+resolve(rest,division_tie)
        return group
    def order(group,division_tie):
        buckets={}
        for t in group: buckets.setdefault(round(PCT[t],9),[]).append(t)
        out=[]
        for p in sorted(buckets,reverse=True):
            grp=buckets[p]
            out+= grp if len(grp)==1 else resolve(grp,division_tie)
        return out
    res={}
    for c in ['AFC','NFC']:
        cteams=[t for t,cc in conf.items() if cc==c and t in PCT]
        by_div={}
        for t in cteams: by_div.setdefault(div[t],[]).append(t)
        leaders=[order(ts,True)[0] for ts in by_div.values()]
        leaders=order(leaders,False)
        rest=order([t for t in cteams if t not in leaders],False)[:3]
        seeds=leaders+rest
        rt=rec_t.set_index('tm')
        res[c]=[dict(seed=i+1,t=t,div=div[t].replace(c+' ',''),w=int(rt.loc[t].w),l=int(rt.loc[t].l),tie=int(rt.loc[t].tie),div_leader=bool(i<4)) for i,t in enumerate(seeds)]
    return res
try:
    out['nfl_seeds']=nfl_seeds()
except Exception as ex:
    print("Postemporada NFL: no se pudo calcular:",ex); out['nfl_seeds']={}
# ----- Futbol americano colegial y draft (18 nov 2026): cfb.py arma docs/datos/cfb.json -----
# Lo de la NFL que necesita: récord de cada equipo, dureza del calendario (para desempatar el orden del draft) y
# necesidades: las 3 áreas donde el equipo está más abajo de la liga (EPA por jugada y capturas).
try:
    import cfb as _cfb
    _rec={r.tm:[int(r.w),int(r.l),int(r.tie)] for r in rec_t.itertuples()}
    _pct=rec_t.set_index('tm').pct.to_dict(); _sos=gm.assign(op=gm.opp.map(_pct)).groupby('tm').op.mean().to_dict()
    _pp=pbp[pbp.play_type.isin(['pass','run'])]
    _m={'op':_pp[_pp['pass']==1].groupby('posteam').epa.mean(),'or':_pp[_pp['pass']!=1].groupby('posteam').epa.mean(),
        'dp':-_pp[_pp['pass']==1].groupby('defteam').epa.mean(),'dr':-_pp[_pp['pass']!=1].groupby('defteam').epa.mean(),
        'sk':pbp[pbp.sack==1].groupby('defteam').size()}
    _rk={k:v.rank(ascending=True) for k,v in _m.items()}   # 1 = el peor de la liga
    _pos={'op':['QB','WR'],'or':['OT','RB'],'dp':['CB','S'],'dr':['DL','LB'],'sk':['EDGE']}
    _nec={}
    for t in _rec:
        L=sorted(((float(_rk[k].get(t,16)),k) for k in _rk))[:3]
        n=[]
        for _r,k in L:
            for p in _pos[k]:
                if p not in n: n.append(p); break
        if L and L[0][0]<=4 and len(_pos[L[0][1]])>1 and _pos[L[0][1]][1] not in n: n.append(_pos[L[0][1]][1])
        _nec[t]=n[:4]
    C=_cfb.arma(int(out['season']),dict(rec=_rec,sos=_sos,nec=_nec))
    if C:
        os.makedirs('docs/datos',exist_ok=True)
        json.dump(C,open('docs/datos/cfb.json','w',encoding='utf-8'),ensure_ascii=False,separators=(',',':'))
        # Consenso de los mocks de la gente (Firestore mocks/{año}_{uid}): lo más escogido en cada selección
        try:
            sa=os.environ.get('FIREBASE_SA','')
            if sa:
                import firebase_admin
                from firebase_admin import credentials, firestore
                if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
                _y=C['draft']['y']; _cnt={}; _n=0
                for d in firestore.client().collection('mocks').where('y','==',_y).stream():
                    m=(d.to_dict() or {}).get('p') or {}
                    if len(m)<8: continue
                    _n+=1
                    for k,v in m.items(): _cnt.setdefault(str(k),{}); _cnt[str(k)][v]=_cnt[str(k)].get(v,0)+1
                _p={k:[max(v,key=v.get),round(100*max(v.values())/sum(v.values()))] for k,v in _cnt.items()}
                json.dump(dict(y=_y,n=_n,p=_p),open('docs/datos/mock_consenso.json','w',encoding='utf-8'),ensure_ascii=False,separators=(',',':'))
                print(f"Colegial: consenso de {_n} mocks")
        except Exception as ex: print("Colegial: consenso no se pudo:",repr(ex)[:200])
        CFB_C=C   # la Quiniela colegial corre más abajo (necesita _alias_uid)
except Exception as ex:
    print("Colegial: no se pudo armar:",repr(ex)[:300])
# ----- Momios de fútbol (1X2) de The Odds API -----
# ESPN casi nunca trae el momio local/visita en fútbol. The Odds API sí (plan gratis: 500 créditos al mes;
# cada liga cuesta 1 crédito con 1 mercado y 1 región). Para no gastar de más, solo se piden momios nuevos en
# las corridas programadas y en la manual ("Run workflow"); las demás (subir archivos, notas, ranking)
# reutilizan momios.json, que la automatización guarda en el repositorio. La clave va en el secret ODDS_API_KEY.
# El emparejamiento con los partidos de ESPN se hace en el navegador (ESPN bloquea a GitHub).
ODDS_KEYS={"mx":"soccer_mexico_ligamx","eng":"soccer_epl","esp":"soccer_spain_la_liga","ita":"soccer_italy_serie_a",
           "ger":"soccer_germany_bundesliga","fra":"soccer_france_ligue_one","ucl":"soccer_uefa_champs_league"}
def _odds_fut():
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td
    import urllib.request as _ur, statistics as _st
    ruta=os.path.join(os.path.dirname(os.path.abspath(__file__)),'momios.json')
    viejo=None
    try: viejo=json.load(open(ruta,encoding='utf-8'))
    except Exception: pass
    clave=os.environ.get("ODDS_API_KEY","").strip(); evento=os.environ.get("GITHUB_EVENT_NAME","")
    nuevo=[]
    if clave and (evento in ("schedule","workflow_dispatch") or viejo is None):
        def am(d): return None if not d or d<=1 else (round((d-1)*100) if d>=2 else round(-100/(d-1)))
        quedan=None
        for lg,sk in ODDS_KEYS.items():
            try:
                url=f"https://api.the-odds-api.com/v4/sports/{sk}/odds?regions=us&markets=h2h&oddsFormat=decimal&apiKey={clave}"
                with _ur.urlopen(_ur.Request(url,headers={"User-Agent":"LaPizarra/1.0"}),timeout=25) as r:
                    quedan=r.headers.get("x-requests-remaining",quedan); ev=json.loads(r.read().decode("utf-8"))
                n=0
                for g in ev:
                    h,a=g.get("home_team"),g.get("away_team"); P={h:[],"Draw":[],a:[]}
                    for b in g.get("bookmakers",[]):
                        for m in b.get("markets",[]):
                            if m.get("key")!="h2h": continue
                            for o in m.get("outcomes",[]):
                                if o.get("name") in P and o.get("price"): P[o["name"]].append(float(o["price"]))
                    if not (P[h] and P["Draw"] and P[a]): continue
                    nuevo.append(dict(k=lg,t=g.get("commence_time"),h=h,a=a,ml=[am(_st.median(P[x])) for x in (h,"Draw",a)])); n+=1
                print(f"Momios fútbol: {lg} {n} partidos")
            except Exception as ex:
                print(f"Momios fútbol: {lg} falló ({str(ex).replace(clave,'***')})")
        print(f"Momios fútbol: créditos que quedan este mes: {quedan}")
        if nuevo:
            json.dump(dict(t=_dt.now(_tz.utc).isoformat(timespec='minutes'),games=nuevo),open(ruta,'w',encoding='utf-8'),ensure_ascii=False)
    elif not clave:
        print("Momios fútbol: falta el secret ODDS_API_KEY; se usan los guardados (si hay)")
    else:
        print(f"Momios fútbol: corrida '{evento}', se reutiliza momios.json del {viejo.get('t') if viejo else '—'} (sin gastar créditos)")
    G=nuevo or (viejo or {}).get("games",[])
    corte=(_dt.now(_tz.utc)-_td(hours=6)).isoformat()
    return [g for g in G if (g.get("t") or "")>=corte[:16]]
try:
    out['odds_fut']=_odds_fut()
except Exception as ex:
    print("Momios fútbol: no se pudieron preparar:",ex); out['odds_fut']=[]
out['week']=wk; out['winners']=sorted(winners)
# Cuentas de usuario (Firebase). firebase_config.txt tiene el bloque que da Firebase al registrar la app web
# ("const firebaseConfig = { apiKey: ..., ... }"), pegado tal cual. Esos valores son públicos por diseño
# (lo que protege los datos son las reglas de Firestore). Si el archivo no existe, las cuentas no aparecen.
def _fb_config():
    import re as _re
    ruta=os.path.join(os.path.dirname(os.path.abspath(__file__)),'firebase_config.txt')
    if not os.path.exists(ruta):
        print("Cuentas: no hay firebase_config.txt; las cuentas quedan apagadas"); return None
    txt=open(ruta,encoding='utf-8').read()
    C=dict(_re.findall(r'["\']?(apiKey|authDomain|projectId|storageBucket|messagingSenderId|appId)["\']?\s*:\s*["\']([^"\']+)["\']',txt))
    falta=[k for k in ('apiKey','authDomain','projectId','appId') if not C.get(k)]
    if falta:
        print("Cuentas: a firebase_config.txt le falta "+", ".join(falta)+"; las cuentas quedan apagadas"); return None
    print(f"Cuentas: Firebase, proyecto {C['projectId']}")
    return C
try:
    out['fb']=_fb_config()
except Exception as ex:
    print("Cuentas: no se pudo leer firebase_config.txt:",ex); out['fb']=None
# ---------- Partido de la semana de la NFL (portada, 6 oct 2026) ----------
# De la semana NFL en curso (la primera con partidos sin resultado). Índice: arrastre en México (3/2) + rivales de
# división (+2) + horario estelar (+1) + línea de 3 o menos (+1) + los dos con récord ganador (+1). Se congela por semana.
try:
    out.setdefault('semana',{})
    NFL_FAMA={"DAL":3,"PIT":3,"SF":3,"LV":3,"GB":3,"NE":3,"KC":3,"PHI":3,"BUF":2,"BAL":2,"DET":2,"MIA":2,"DEN":2,"NYG":2,"CHI":2,"SEA":2,"LA":2,"MIN":2}
    NFL_DIV=[{"BUF","MIA","NE","NYJ"},{"BAL","CIN","CLE","PIT"},{"HOU","IND","JAX","TEN"},{"DEN","KC","LV","LAC"},
             {"DAL","NYG","PHI","WAS"},{"CHI","DET","GB","MIN"},{"ATL","CAR","NO","TB"},{"ARI","LA","SF","SEA"}]
    _S=out.get('sched') or []
    _pend=[x for x in _S if x.get('hs') is None and x.get('ko')]
    if _pend:
        _w=min(x['w'] for x in _pend)
        _rec={r['t']:(r.get('w') or 0,r.get('l') or 0) for r in (out.get('pr_nfl') or [])}
        _prev={}
        _semf=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos','semana.json')
        if os.path.exists(_semf):
            try: _prev=json.load(open(_semf,encoding='utf-8')).get('nfl') or {}
            except Exception: _prev={}
        def _idx(x):
            sc=NFL_FAMA.get(x['a'],0)+NFL_FAMA.get(x['h'],0)
            if any(x['a'] in d and x['h'] in d for d in NFL_DIV): sc+=2
            h=int(x['ko'][11:13])
            if h<=4: sc+=1                                    # 00–04 UTC = noche en EE.UU. (jueves, domingo y lunes por la noche)
            if x.get('sp') is not None and abs(x['sp'])<=3: sc+=1
            ra=_rec.get(x['a'],(0,0)); rh=_rec.get(x['h'],(0,0))
            if ra[0]>=ra[1] and rh[0]>=rh[1] and sum(ra)+sum(rh)>0: sc+=1
            return sc
        G=[x for x in _S if x['w']==_w and x.get('ko')]
        fijo=_prev.get('id') if _prev.get('w')==_w else None
        x=next((g for g in G if g['id']==fijo),None) or max(G,key=_idx)
        div=any(x['a'] in d and x['h'] in d for d in NFL_DIV)
        out['semana']['nfl']=dict(w=_w,id=x['id'],ko=x['ko'],badge="Rivales de división" if div else "",i=_idx(x))   # ko: el Worker cierra la votación a esa hora
        print(f"Partido de la semana (NFL): {x['a']} @ {x['h']}, semana {_w} (índice {_idx(x)}{', congelado' if fijo else ''})")
    _semf=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos','semana.json')
    os.makedirs(os.path.dirname(_semf),exist_ok=True)
    json.dump(out['semana'],open(_semf,'w',encoding='utf-8'),ensure_ascii=False)
except Exception as ex:
    print("Partido de la semana (NFL): no se pudo escoger:",ex)

# ----- Quiniela Liga MX (19 oct 2026): estilo Progol, L / E / V por partido, se cierra con el primer partido de la jornada -----
# D.qmx = {s: "A2026" (torneo), n: "Apertura 2026", J: {"13": {pr: primer kickoff (s), p: [[fixture, kickoff, id local, id visita,
#          goles L, goles V, estado, [pL, pE, pV] (probabilidades de las casas, % redondeado) o null], …]}}}
# Firebase: qmx_jornadas/{s}-{j} = {s, j, primero: kickoff del primer partido} para las jornadas que no han empezado
# (las reglas solo aceptan picks en qmx_picks/{s}-{j}_{uid} antes de "primero"; los picks ajenos se leen después).
def _pz_err(donde,ex):
    import traceback
    t="".join(traceback.format_exception(type(ex),ex,ex.__traceback__)[-3:])[-600:]
    print(donde+":",ex); _PZ_ERR.append({"donde":donde,"error":str(ex)[:300],"traza":t})
    try:
        r=os.path.join(aqui,'docs','datos','estado_build.json'); os.makedirs(os.path.dirname(r),exist_ok=True)
        json.dump({"al":datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ"),"errores":_PZ_ERR},open(r,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
    except Exception: pass
_PZ_ERR=[]
try:   # se empieza limpio en cada corrida
    os.makedirs(os.path.join(aqui,'docs','datos'),exist_ok=True)
    json.dump({"al":datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ"),"errores":[]},open(os.path.join(aqui,'docs','datos','estado_build.json'),'w',encoding='utf-8'))
except Exception: pass
QMX_DESDE_T={"A2026":13}   # primera jornada de la quiniela por torneo (la página usa lo mismo); desde el Clausura 2027, la 1
def _alias_uid(db,uid):
    """Nombre corto de un usuario para las tablas: alias de La Quinteta, nombre de la cuenta ("Santiago M.") o lo que va antes de la @."""
    try:
        u=db.collection('usuarios').document(uid).get().to_dict() or {}
        for v in (u.get("q5") or {}).values():
            if isinstance(v,dict) and v.get("a"): return str(v["a"])[:24]
    except Exception: pass
    try:
        from firebase_admin import auth as _fa
        au=_fa.get_user(uid); p=(au.display_name or "").split()
        if p: return (p[0]+(f" {p[1][0].upper()}." if len(p)>1 else ""))[:24]
        return (au.email or "").split("@")[0][:14] or "Jugador"
    except Exception: return "Jugador"

_AMIGOS={}
def _feed_post(db,uid,clave,g,tx,big,det):
    """Publica en el feed de Amigos (28 oct 2026): posts/{uid_clave} y una copia en feeds/{uid}/i de la persona y de cada amigo.
    Si ya existe no hace nada (cada resultado se publica una sola vez)."""
    import re as _re2
    from firebase_admin import firestore as _fs
    pid=_re2.sub(r"[^A-Za-z0-9_-]","-",f"{uid}_{clave}")[:140]
    ref=db.collection('posts').document(pid)
    if ref.get().exists: return False
    ref.set(dict(uid=uid,g=g,tx=tx[:160],big=str(big)[:12],det=det[:80],t=_fs.SERVER_TIMESTAMP,r=dict(f=0,j=0,p=0),nc=0))
    if uid not in _AMIGOS:
        _AMIGOS[uid]=[next((u for u in (d.to_dict() or {}).get('u',[]) if u!=uid),None) for d in db.collection('amistades').where('u','array_contains',uid).stream() if (d.to_dict() or {}).get('est')=='ok']
    for u in [uid]+[x for x in _AMIGOS[uid] if x]:
        db.collection('feeds').document(u).collection('i').document(pid).set(dict(de=uid,t=_fs.SERVER_TIMESTAMP))
    return True

SMX_DESDE={"A2026":16}   # Survivor Liga MX: en el Apertura 2026 es de prueba (jornadas 16 y 17); desde el Clausura 2027, jornada 1
QMX_NOMJ={"18":"los cuartos de final","19":"las semifinales","20":"la final"}
def _qmx_jtx(j): return QMX_NOMJ.get(str(j),f"la jornada {j}")
def _qmx():
    import unicodedata, re as _re
    if 'AF_FX' not in globals() or 'mx' not in AF_FX: print("Quiniela Liga MX: sin partidos de API-Football"); return
    F,torneo=AF_FX['mx']
    if not torneo: return
    # 13 nov 2026: la Liguilla también entra a la quiniela, como tres "jornadas" más: 18 = cuartos, 19 = semis y 20 = final
    # (ida y vuelta juntas). Cuenta el resultado de los 90 minutos de cada partido. El Survivor sigue siendo solo de la 1 a la 17.
    def _qmx_ronda(f):
        if af_regular(f): return str((f["league"].get("round") or "").rsplit("-",1)[-1].strip())
        rd=str((f.get("league") or {}).get("round") or "").lower()
        if "play" in rd: return None
        return "18" if "quarter" in rd else "19" if "semi" in rd else "20" if "final" in rd else None
    F=[f for f in F if af_torneo(f)==torneo and _qmx_ronda(f)]
    if not [f for f in F if af_regular(f)]: return
    año=min(datetime.fromtimestamp(f["fixture"]["timestamp"]).year for f in F)
    slug=f"{torneo[0]}{año}"
    nrm=lambda t:_re.sub(r"[^a-z ]","",unicodedata.normalize("NFKD",t or "").encode("ascii","ignore").decode().lower())
    try: M=[g for g in (json.load(open(os.path.join(aqui,'momios.json'),encoding='utf-8')).get('games') or []) if g.get('k')=='mx']
    except Exception: M=[]
    imp=lambda a:100/(a+100) if a>0 else -a/(-a+100)
    def prob(f):
        ts=f["fixture"]["timestamp"]; h=set(nrm(f["teams"]["home"]["name"]).split()); a=set(nrm(f["teams"]["away"]["name"]).split())
        for g in M:
            try: t=datetime.strptime(g['t'],"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=ZoneInfo("UTC")).timestamp()
            except Exception: continue
            if abs(t-ts)>6*3600: continue
            if h & set(nrm(g['h']).split()) and a & set(nrm(g['a']).split()) and len(g.get('ml') or [])==3:
                p=[imp(x) for x in g['ml']]; S=sum(p); return [round(x/S*100) for x in p]
        return None
    J={}
    for f in F:
        j=_qmx_ronda(f); fx=f["fixture"]; G=f.get("goals") or {}
        if (fx.get("status") or {}).get("short") in ("AET","PEN"): G=(f.get("score") or {}).get("fulltime") or G   # en la quiniela cuentan los 90 minutos
        J.setdefault(j,{"p":[]})["p"].append([fx["id"],fx["timestamp"],f["teams"]["home"]["id"],f["teams"]["away"]["id"],G.get("home"),G.get("away"),(fx.get("status") or {}).get("short") or "",prob(f)])
    for j,x in J.items():
        x["p"].sort(key=lambda r:(r[1],r[0])); vivos=[r[1] for r in x["p"] if r[6] not in ("PST","CANC","ABD")]
        x["pr"]=min(vivos) if vivos else min(r[1] for r in x["p"])
    out['qmx']={"s":slug,"n":f"{torneo} {año}","y":(F[0].get("league") or {}).get("season"),"J":J}
    # Escudos de la Liga MX en nuestro sitio (23 nov 2026): las imágenes para compartir (canvas) no pueden usar los de
    # media.api-sports.io (no dan permiso CORS). Se bajan una sola vez a docs/datos/escudos/{id}.png.
    try:
        _de=os.path.join(aqui,'docs','datos','escudos'); os.makedirs(_de,exist_ok=True); _n=0
        for _id in {r[k] for x in J.values() for r in x["p"] for k in (2,3)}:
            _f=os.path.join(_de,f"{_id}.png")
            if os.path.exists(_f): continue
            _r=urllib.request.Request(f"https://media.api-sports.io/football/teams/{_id}.png",headers={"User-Agent":"lapizarra.mx"})
            with urllib.request.urlopen(_r,timeout=30) as _x: open(_f,'wb').write(_x.read()); _n+=1
        if _n: print(f"Escudos de la Liga MX: {_n} nuevos en datos/escudos")
    except Exception as ex: print("Escudos de la Liga MX:",repr(ex)[:150])
    # ----- Llave de la Liguilla (28 oct 2026) -----
    # Se abre cuando termina la fase regular (o ya hay cuartos en API-Football) y se cierra con el primer partido de cuartos.
    # out['qmx']['L'] = {sem: [ids del 1º al 8º], pr: primer partido de cuartos (o None si no hay horarios), r: {q, s, c}}
    # r = quién pasó de cuartos (q), quién llegó a la final (s) y el campeón (c). Series a dos partidos: gana el global; en
    # cuartos y semis, si empatan pasa el mejor de la tabla; en la final cuenta el ganador del partido de vuelta (tiempo extra o penales).
    LLAVE=None
    try:
        FINS=("FT","AET","PEN","AWD","WO")
        st=lambda f:(f["fixture"].get("status") or {}).get("short")
        FR=[f for f in F if af_regular(f)]   # F ya trae también la Liguilla (13 nov 2026)
        fin_reg=all(st(f) in FINS+("PST","CANC","ABD") for f in FR)
        KO=[f for f in AF_FX['mx'][0] if af_torneo(f)==torneo and not af_regular(f)]
        rn=lambda f:str((f.get("league") or {}).get("round") or "").lower()
        QF=[f for f in KO if "quarter" in rn(f)]; SF=[f for f in KO if "semi" in rn(f)]; FI=[f for f in KO if "final" in rn(f) and "semi" not in rn(f) and "quarter" not in rn(f)]
        if fin_reg or QF:
            sem=[]
            try:
                S=af("standings",league=262,season=out['qmx']['y'])
                tablas=S[0]["league"]["standings"] if S else []
                tab=next((t for t in tablas if t and torneo.lower() in str(t[0].get("group","")).lower()),tablas[0] if tablas else [])
                sem=[r["team"]["id"] for r in sorted(tab,key=lambda r:r["rank"])][:8]
            except Exception as ex: _pz_err("Llave de la Liguilla: tabla de API-Football",ex)
            if len(sem)<8:   # respaldo: tabla calculada con los resultados (puntos, diferencia, goles a favor)
                Tb={}
                for f in FR:
                    if st(f) not in FINS: continue
                    h,a=f["teams"]["home"]["id"],f["teams"]["away"]["id"]; G=f.get("goals") or {}; gh,ga=G.get("home") or 0,G.get("away") or 0
                    for t,gf,gc in ((h,gh,ga),(a,ga,gh)):
                        x=Tb.setdefault(t,[0,0,0]); x[0]+=3 if gf>gc else 1 if gf==gc else 0; x[1]+=gf-gc; x[2]+=gf
                sem=[t for t,_ in sorted(Tb.items(),key=lambda kv:(-kv[1][0],-kv[1][1],-kv[1][2]))][:8]
            # 23 nov 2026: API-Football trajo un lugar de la tabla sin id de equipo (None). Si ya están los cuartos, el que falta
            # es el rival de su pareja (1-8, 2-7, 3-6, 4-5) en esos partidos.
            if len(sem)==8 and None in sem and QF:
                rival={}
                for f in QF:
                    h,a=f["teams"]["home"]["id"],f["teams"]["away"]["id"]; rival.setdefault(h,set()).add(a); rival.setdefault(a,set()).add(h)
                for i in range(8):
                    if sem[i] is None and sem[7-i] is not None:
                        c=[x for x in rival.get(sem[7-i],()) if x not in sem]
                        if len(c)==1: sem[i]=c[0]; print(f"Llave de la Liguilla: el lugar {i+1} venía vacío; se completó con los cuartos ({c[0]})")
            pos={t:i for i,t in enumerate(sem)}
            def gana(fs,final=False):
                if len(fs)<2 or any(st(f) not in FINS for f in fs): return None
                ag={}
                for f in fs:
                    G=f.get("goals") or {}
                    for lado in ("home","away"): t=f["teams"][lado]["id"]; ag[t]=ag.get(t,0)+(G.get(lado) or 0)
                if len(ag)!=2: return None
                (t1,g1),(t2,g2)=ag.items()
                if g1!=g2: return t1 if g1>g2 else t2
                if final:
                    u=max(fs,key=lambda f:f["fixture"]["timestamp"])
                    for lado in ("home","away"):
                        if u["teams"][lado].get("winner"): return u["teams"][lado]["id"]
                    return None
                return min((t1,t2),key=lambda t:pos.get(t,99))
            def series(L):
                P={}
                for f in L: P.setdefault(frozenset((f["teams"]["home"]["id"],f["teams"]["away"]["id"])),[]).append(f)
                return list(P.values())
            rq=[w for w in (gana(x) for x in series(QF)) if w]; rs=[w for w in (gana(x) for x in series(SF)) if w]
            rc=next((w for w in (gana(x,True) for x in series(FI)) if w),None)
            vivos=[f["fixture"]["timestamp"] for f in QF if st(f) not in ("PST","CANC","ABD")]
            LLAVE={"sem":sem,"pr":min(vivos) if vivos else None,"r":{"q":rq,"s":rs,"c":rc}}
            out['qmx']['L']=LLAVE
            print(f"Llave de la Liguilla: {len(sem)} sembrados; cierra {LLAVE['pr']}; resultados {LLAVE['r']}")
    except Exception as ex: _pz_err("Llave de la Liguilla",ex)
    ahora=time.time(); abiertas=sorted([int(j) for j,x in J.items() if x["pr"]>ahora])
    print(f"Quiniela Liga MX: {torneo} {año}, {len(J)} jornadas; abiertas: {abiertas[:3]}; con momios: {sum(1 for x in J.values() for r in x['p'] if r[7])}")
    sa=os.environ.get('FIREBASE_SA','').strip()
    if not sa: print("Quiniela Liga MX: no hay FIREBASE_SA; no se suben las jornadas"); return
    import firebase_admin
    from firebase_admin import credentials, firestore
    if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db=firestore.client()
    for j in abiertas[:3]:
        db.collection('qmx_jornadas').document(f"{slug}-{j}").set(dict(s=slug,j=j,primero=datetime.fromtimestamp(J[str(j)]["pr"],tz=ZoneInfo("UTC"))))
    if abiertas: print(f"Quiniela Liga MX: jornadas {abiertas[:3]} en Firebase")
    if LLAVE and LLAVE.get("pr") and len(LLAVE.get("sem") or [])==8:   # la llave se guarda como una "jornada" más: qmx_picks/{slug}-llave_{uid}
        db.collection('qmx_jornadas').document(f"{slug}-llave").set(dict(s=slug,j="llave",primero=datetime.fromtimestamp(LLAVE["pr"],tz=ZoneInfo("UTC"))))
    # Tabla general (27 oct 2026): aciertos de todos los que tienen picks, por jornada cerrada (desde la 13).
    # docs/datos/qmx_tabla.json = {s, al, j:{j:{fin, goles}}, t:{hash12(uid):{a, j:{j:[aciertos, pronóstico de goles]}}}}
    try:
        import hashlib
        from firebase_admin import auth as _fa
        cerr=sorted([int(j) for j,x in J.items() if x["pr"]<=ahora and int(j)>=QMX_DESDE_T.get(slug,1)])
        U={}; ULL={}
        for d in db.collection('qmx_picks').where('s','==',slug).stream():
            x=d.to_dict() or {}
            if x.get("uid") and x.get("j")=="llave": ULL[x["uid"]]=x; continue
            if x.get("uid") and str(x.get("j")) in J and int(x.get("j"))>=QMX_DESDE_T.get(slug,1): U.setdefault(x["uid"],{})[int(x["j"])]=x
        FIN=("FT","AET","PEN","AWD","WO")
        res=lambda r:None if r[6] not in FIN or r[4] is None else ("L" if r[4]>r[5] else "V" if r[4]<r[5] else "E")
        JJ={}
        for j in cerr:
            P=J[str(j)]["p"]; JJ[str(j)]=dict(fin=all(r[6] in FIN+("PST","CANC","ABD") for r in P),goles=sum((r[4] or 0)+(r[5] or 0) for r in P if r[6] in FIN))
        alias=lambda uid:_alias_uid(db,uid)
        # Premios de la jornada (3 nov 2026): cuántos escogieron cada opción, para "El Valiente" (el acierto que menos gente tenía)
        CU={}
        for uid,M in U.items():
            for j,x in M.items():
                for rid,k in (x.get("p") or {}).items(): CU.setdefault((j,str(rid)),{}).setdefault(k,0); CU[(j,str(rid))][k]+=1
        T={}
        for uid,M in U.items():
            jj={}
            for j in cerr:
                x=M.get(j)
                if not x: continue
                p=x.get("p") or {}
                ok=[r for r in J[str(j)]["p"] if res(r) and p.get(str(r[0]))==res(r)]
                v=None
                for r in ok:
                    c=CU.get((j,str(r[0])),{}); tot=sum(c.values()) or 1; sh=round(100*c.get(res(r),0)/tot)
                    if v is None or sh<v[0]: v=[sh,r[0],res(r)]
                jj[str(j)]=[len(ok),x.get("g")]+([v] if v else [])
            T[hashlib.sha256(uid.encode()).hexdigest()[:12]]=dict(a=alias(uid),j=jj)
        # Llave: 1 punto por cada equipo que aciertas que pasa a semis, 3 por cada finalista y 5 por el campeón (máximo 15)
        if LLAVE and LLAVE.get("pr") and ahora>=LLAVE["pr"]:
            R=LLAVE["r"]
            for uid,x in ULL.items():
                p=x.get("p") or {}; q=[int(t) for t in (p.get("q") or []) if str(t).isdigit()][:4]; s2=[int(t) for t in (p.get("s") or []) if str(t).isdigit()][:2]; c=p.get("c")
                pts=sum(1 for t in q if t in R["q"])+3*sum(1 for t in s2 if t in R["s"])+(5 if c is not None and str(c).isdigit() and int(c)==R["c"] else 0)
                h=hashlib.sha256(uid.encode()).hexdigest()[:12]
                T.setdefault(h,dict(a=alias(uid),j={}))["ll"]=pts
        # Feed de Amigos: los aciertos de cada jornada terminada en los últimos 4 días (una vez por persona y jornada)
        try:
            pub=0
            for j in cerr:
                P=J[str(j)]["p"]; n=sum(1 for r in P if r[6] in FIN)
                if not JJ[str(j)]["fin"] or not n or ahora-max(r[1] for r in P)>4*86400: continue
                for uid,M in U.items():
                    if j not in M: continue
                    a=sum(1 for r in P if res(r) and (M[j].get("p") or {}).get(str(r[0]))==res(r))
                    if _feed_post(db,uid,f"qmxr-{slug}-{j}","mx",f"le atinó a {a} de {n} en {_qmx_jtx(j)}",f"{a}/{n}","Quiniela Liga MX"): pub+=1
                # premios de la jornada entre todos (con 3 jugadores o más): El Profeta, El Valiente y El Salado
                E=[(uid,T[hashlib.sha256(uid.encode()).hexdigest()[:12]]["j"].get(str(j))) for uid in U if j in U[uid]]
                E=[(u,x) for u,x in E if x]
                if len(E)>=3:
                    gl=JJ[str(j)]["goles"]; dg=lambda x:abs(x[1]-gl) if x[1] is not None else 99
                    pro=sorted(E,key=lambda e:(-e[1][0],dg(e[1])))[0]
                    sal=sorted(E,key=lambda e:(e[1][0],-dg(e[1])))[0]
                    va=sorted([e for e in E if len(e[1])>2],key=lambda e:e[1][2][0])
                    if pro[1][0]>0 and _feed_post(db,pro[0],f"qmxpro-{slug}-{j}","mx",f"es «El Profeta» de {_qmx_jtx(j)}: {pro[1][0]} aciertos, el mejor de todos","🔮","Premios de la jornada · Quiniela Liga MX"): pub+=1
                    if va and va[0][1][2][0]<=34:
                        v=va[0][1][2]; rr=next((r for r in P if r[0]==v[1]),None)
                        if rr and _feed_post(db,va[0][0],f"qmxval-{slug}-{j}","mx",f"es «El Valiente» de {_qmx_jtx(j)}: le atinó a un resultado que solo escogió el {v[0]}%","🦁","Premios de la jornada · Quiniela Liga MX"): pub+=1
                    if sal[0]!=pro[0] and _feed_post(db,sal[0],f"qmxsal-{slug}-{j}","mx",f"se llevó «El Salado» de {_qmx_jtx(j)} con {sal[1][0]} aciertos 🧂","🧂","Premios de la jornada · Quiniela Liga MX"): pub+=1
            if pub: print(f"Amigos: {pub} resultados de la Quiniela Liga MX publicados")
        except Exception as ex: _pz_err("Amigos: resultados de la Quiniela Liga MX",ex)
        _r=os.path.join(aqui,'docs','datos','qmx_tabla.json'); os.makedirs(os.path.dirname(_r),exist_ok=True)
        json.dump(dict(s=slug,al=datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ"),j=JJ,t=T,L=LLAVE),open(_r,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
        print(f"Quiniela Liga MX: tabla general con {len(T)} jugadores; jornadas cerradas {cerr}")
    except Exception as ex: _pz_err("Quiniela Liga MX: tabla general",ex)
    # ----- Survivor Liga MX (29 oct 2026) -----
    # Cada jornada escoges un equipo que GANE; si empata o pierde, quedas fuera. No se repite equipo. Si no haces pick, fuera.
    # Partido pospuesto o cancelado: sigues vivo. Se cierra con el primer partido de la jornada (qmx_jornadas, igual que la quiniela).
    # Firestore smx_picks/{s}-{j}_{uid} = {uid, jid, j, s, e: id del equipo, t}. Tabla: docs/datos/smx_tabla.json =
    # {s, desde, al, t: {hash12(uid): {a, c: jornada en que cayó o None, m: motivo, n: jornadas sobrevividas, p: {j: [equipo, G|E|P|S|-]}}}}
    try:
        import hashlib
        desde=SMX_DESDE.get(slug,1)
        cerrS=sorted([int(j) for j,x in J.items() if x["pr"]<=ahora and desde<=int(j)<=17])
        US={}
        for d in db.collection('smx_picks').where('s','==',slug).stream():
            x=d.to_dict() or {}
            if x.get("uid") and str(x.get("j")) in J: US.setdefault(x["uid"],{})[int(x["j"])]=x.get("e")
        FIN=("FT","AET","PEN","AWD","WO")
        TS={}
        for uid,M in US.items():
            usados=set(); pp={}; c=None; mot=""; n=0
            for j in cerrS:
                e=M.get(j)
                if e is None: c=j; mot="no hizo pick"; break
                if e in usados: pp[str(j)]=[e,"P"]; c=j; mot="repitió equipo"; break
                usados.add(e)
                r=next((r for r in J[str(j)]["p"] if e in (r[2],r[3])),None)
                if not r: c=j; mot="equipo sin partido"; break
                if r[6] in ("PST","CANC","ABD"): pp[str(j)]=[e,"S"]; n+=1; continue
                if r[6] not in FIN or r[4] is None: pp[str(j)]=[e,"-"]; break
                gy,gr=(r[4],r[5]) if r[2]==e else (r[5],r[4])
                st="G" if gy>gr else "P" if gy<gr else "E"; pp[str(j)]=[e,st]
                if st!="G": c=j; mot="empató" if st=="E" else "perdió"; break
                n+=1
            TS[hashlib.sha256(uid.encode()).hexdigest()[:12]]=dict(a=_alias_uid(db,uid),c=c,m=mot,n=n,p=pp)
        _r=os.path.join(aqui,'docs','datos','smx_tabla.json')
        json.dump(dict(s=slug,desde=desde,al=datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ"),t=TS),open(_r,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
        print(f"Survivor Liga MX: {len(TS)} jugadores, {sum(1 for x in TS.values() if x['c'] is None)} vivos; jornadas cerradas {cerrS}")
    except Exception as ex: _pz_err("Survivor Liga MX: tabla",ex)
try:
    _qmx()
except Exception as ex:
    _pz_err("Quiniela Liga MX: no se pudo preparar",ex)

# ----- Fantasy Champions (19 oct 2026) -----
# Versión simple: 11 jugadores (1 POR, 4 DEF, 4 MED, 2 DEL), presupuesto 80, máximo 3 por equipo, capitán x2,
# 2 cambios gratis por jornada (cada extra −4), cierre con el primer partido de la jornada. Arranca en la jornada 4.
# docs/datos/fan_ucl.json = {s, desde, al, j:{clave:{n, pr, fin, ok}}, eq:{tid:[nombre, abreviatura, logo]},
#   jug:[[id, nombre, tid, pos, precio]], pts:{clave:{id:[pts, min, g, a, cs, yc, rc, sv]}}, tabla:{hash:{a, t, j:{clave:pts}, eq, c, cam}}}
# Precios: con lo que cada jugador hizo en la Champions esta temporada y la anterior, su posición y el nivel de su equipo.
# Fijos en la fase de liga; se recalculan una vez al empezar las eliminatorias.
# Firebase: fan_jornadas/{s}-{clave} = {primero}; los onces en fan_ucl/{s}-{clave}_{uid} = {uid, jid, j, s, eq:[11 ids], c, a, t}.
import re
FAN_DESDE="L3"   # 27 oct 2026: cuenta desde la 3 (los primeros onces se guardaron antes de que empezara)
# Posiciones que cambió API-Football al refrescar plantillas el 26 oct; se regresan a las que tenían cuando se armaron los onces.
FAN_POS_FIX={"207":"F","247":"F","269":"F","510":"F","753":"M","756":"M","862":"M","909":"M","927":"M","1157":"D","1422":"M","2489":"M","7334":"M","7756":"M","9971":"F","10077":"M","10238":"D","15876":"D","18592":"M","21568":"M","22236":"M","26252":"F","26475":"M","31010":"M","31042":"M","36905":"M","37438":"F","40809":"M","43036":"M","44594":"D","63274":"D","66353":"M","67889":"M","128533":"M","129695":"M","129791":"F","135273":"M","142959":"F","157997":"F","158644":"M","162718":"M","181786":"M","195103":"M","271327":"M","274300":"F","282126":"F","300885":"M","307835":"M","309792":"M","312615":"M","314266":"M","323936":"M","324019":"D","326067":"M","328225":"M","329409":"F","336657":"D","342163":"F","342188":"F","349001":"D","350037":"F","365840":"M","371228":"D","383041":"M","386287":"M","386828":"M","404097":"M","425714":"F","442048":"M","446249":"F","452685":"F","458540":"M","478991":"M","491248":"F","568008":"M"}
FAN_PG={"G":6,"D":6,"M":5,"F":4}; FAN_CS={"G":4,"D":4,"M":1,"F":0}
FAN_TIER={"A":["Real Madrid","Manchester City","Bayern München","Bayern Munich","Paris Saint Germain","Paris Saint-Germain","Barcelona","Liverpool","Arsenal","Inter"],
          "B":["Atletico Madrid","Atlético Madrid","Borussia Dortmund","Napoli","Manchester United","Aston Villa","RB Leipzig","FC Porto","Sporting CP","AS Roma",
               "Villarreal","Real Betis","VfB Stuttgart","PSV Eindhoven","Feyenoord","Galatasaray","Fenerbahçe","Lille","Lens","Como"]}
def _fan_pos(p):
    p=(p or "").lower()
    return "G" if p.startswith("goal") else "D" if p.startswith("def") else "F" if p.startswith("att") or p.startswith("for") else "M"
def _fan_jkey(f):
    rd=str((f.get("league") or {}).get("round") or "")
    m=re.match(r"league stage\s*-\s*(\d+)",rd,re.I)
    if m: return "L"+m.group(1)
    base={"knockout round play-offs":"PO","round of 16":"OF","quarter-finals":"CF","semi-finals":"SF","final":"FI"}.get(rd.lower().strip())
    return base
FAN_NOM={"PO":"Play-off","PI":"Play-in","OF":"Octavos","CF":"Cuartos","SF":"Semifinales","FI":"Final"}
# Fantasy Liga MX (29 oct 2026): el mismo juego con los jugadores de Liga MX. Jornadas J1…J17 y la Liguilla (play-in, cuartos,
# semis y final, ida y vuelta). Se estrena con la jornada que siga cuando se publique por primera vez (se guarda en "desde").
FAN_MX_TIER={"A":{2287,2281,2295,2279,2282},"B":{2278,2286,2292,2289,2283}}
def _fan_jkey_mx(f):
    if af_regular(f): return "J"+str((f["league"].get("round") or "").rsplit("-",1)[-1].strip())
    rd=str((f.get("league") or {}).get("round") or "").lower()
    return "PI" if "play" in rd else "CF" if "quarter" in rd else "SF" if "semi" in rd else "FI" if "final" in rd else None
def _fan_pts(pos,s,cs_eq,og=0):
    g=s.get("games") or {}; mins=g.get("minutes") or 0
    if mins<=0: return None
    gl=s.get("goals") or {}; ca=s.get("cards") or {}; pe=s.get("penalty") or {}
    G=gl.get("total") or 0; A=gl.get("assists") or 0; SV=gl.get("saves") or 0; YC=ca.get("yellow") or 0; RC=ca.get("red") or 0
    cs=1 if (cs_eq and mins>=60) else 0
    p=(2 if mins>=60 else 1)+G*FAN_PG[pos]+A*3+cs*FAN_CS[pos]+(SV//3 if pos=="G" else 0)-YC-3*RC-2*(pe.get("missed") or 0)-2*og
    return [p,mins,G,A,cs,YC,RC,SV]
def _fan_ts(t):
    try: return t.timestamp() if hasattr(t,"timestamp") else float(t)/(1000 if float(t)>1e11 else 1)
    except Exception: return None
def _fan_ucl(liga="ucl"):
    import hashlib
    MX=liga=="mx"; NOMF="Fantasy Liga MX" if MX else "Fantasy Champions"; LP="J" if MX else "L"
    if 'AF_FX' not in globals() or liga not in AF_FX: print(NOMF+": sin partidos"); return
    if MX:
        _F,torneo=AF_FX['mx']
        if not torneo: return
        F=[f for f in _F if af_torneo(f)==torneo and _fan_jkey_mx(f)]
        jkey=_fan_jkey_mx
    else:
        F=[f for f in AF_FX['ucl'][0] if _fan_jkey(f)]; jkey=_fan_jkey
    if not F: return
    s=(F[0].get("league") or {}).get("season")
    slug=f"MX{torneo[0]}{min(datetime.fromtimestamp(f['fixture']['timestamp']).year for f in F if af_regular(f))}" if MX else f"UCL{s}"
    ruta=os.path.join(aqui,'docs','datos','fan_mx.json' if MX else 'fan_ucl.json')
    try: P=json.load(open(ruta,encoding='utf-8'))
    except Exception: P={}
    if P.get("s")!=s or (MX and P.get("slug")!=slug): P={}
    # jornadas: fase de liga por número; eliminatorias por ronda y semana (ida / vuelta)
    G={}
    for f in F:
        k=jkey(f)
        if not k.startswith(LP):
            sem=datetime.fromtimestamp(f["fixture"]["timestamp"],tz=ZoneInfo("UTC")).isocalendar()
            k=f"{k}-{sem[0]}{sem[1]:02d}"
        G.setdefault(k,[]).append(f)
    ko={}
    for k in sorted([k for k in G if not k.startswith(LP)],key=lambda k:min(f["fixture"]["timestamp"] for f in G[k])):
        b=k.split("-")[0]; ko[b]=ko.get(b,0)+1; ko[k]=(b,ko[b])
    nko={b:sum(1 for k in ko if isinstance(ko[k],tuple) and ko[k][0]==b) for b in FAN_NOM}
    J={}
    for k,L in G.items():
        vivos=[f for f in L if (f["fixture"].get("status") or {}).get("short") not in ("PST","CANC","ABD")]
        pr=min(f["fixture"]["timestamp"] for f in (vivos or L)); fin=all((f["fixture"].get("status") or {}).get("short") in AF_FIN|{"PST","CANC","ABD"} for f in L)
        n=f"Jornada {k[1:]}" if k.startswith(LP) else (FAN_NOM[ko[k][0]] if (nko.get(ko[k][0],0)<=1 if MX else ko[k][0]=="FI") else f"{FAN_NOM[ko[k][0]]} · {'ida' if ko[k][1]==1 else 'vuelta'}")
        J[k]=dict(n=n,pr=pr,fin=fin,f=[f["fixture"]["id"] for f in L])
    orden=sorted(J,key=lambda k:J[k]["pr"])
    if MX:   # se estrena con la primera jornada que todavía no empieza cuando se publica por primera vez
        DESDE=P.get("desde") or next((k for k in orden if J[k]["pr"]>time.time()+3600),orden[-1])
    else: DESDE=FAN_DESDE
    desde=orden.index(DESDE) if DESDE in orden else 0
    # plantillas de los equipos (una vez por semana)
    tids=sorted({f["teams"][x]["id"] for f in F if jkey(f).startswith(LP) for x in ("home","away")})
    eq=P.get("eq") or {}; jug={str(r[0]):r for r in (P.get("jug") or [])}; tab0=P.get("tabla") or {}
    for k,v in ({} if MX else FAN_POS_FIX).items():
        if k in jug: jug[k][3]=v
    viejo=(time.time()-(P.get("sq_t") or 0))>6*86400
    if viejo or not jug:
        try: cods={k:v[1] for k,v in AF_EQ.items()} if MX else af_codigos(2,s)
        except Exception: cods={}
        nuevos={}
        for tid in tids:
            try: R=af("players/squads",team=tid)
            except Exception as ex: print(NOMF+": plantilla",tid,ex); continue
            for x in R:
                t=x.get("team") or {}; eq[str(tid)]=[AF_EQ[tid][0] if MX and tid in AF_EQ else AF_NOMBRE.get(t.get("name"),t.get("name") or ""),cods.get(tid) or (t.get("name") or "XXX")[:3].upper(),t.get("logo") or ""]
                for p in x.get("players") or []:
                    nuevos[str(p["id"])]=[p["id"],(p.get("name") or "").strip(),tid,_fan_pos(p.get("position")),None]
        if nuevos:
            for k,v in nuevos.items():   # se conservan el precio y la posición (para no romper onces ya guardados)
                if k in jug: v[3]=jug[k][3]; v[4]=jug[k][4]
            jug=nuevos; P["sq_t"]=time.time()
    # precios
    ahora=time.time(); actual=next((k for k in orden if J[k]["pr"]>ahora),orden[-1])
    repreciar=(not actual.startswith(LP)) and not P.get("rep_ko")
    def hist(nombre):
        try: return {r["id"]:r for r in json.load(open(os.path.join(aqui,'docs','datos',nombre),encoding='utf-8')).get("filas",[])}
        except Exception: return {}
    if MX: H1=hist('jugadores_mx.json'); H0=hist(f'jugadores_mx_{s-1}_Clausura.json' if torneo=="Apertura" else f'jugadores_mx_{s}_Apertura.json')
    else: H1=hist('jugadores_ucl.json'); H0=hist(f'jugadores_ucl_{s-1}.json')
    def est(r,pos):
        if not r or not r.get("ap"): return None,0
        ap=r["ap"]; mins=r.get("min") or 0
        p=sum([(2 if mins/ap>=60 else 1)*ap,(r.get("g") or 0)*FAN_PG[pos],(r.get("as") or 0)*3,(r.get("cs") or 0)*FAN_CS[pos] if pos in "GD" else 0,
               (r.get("sv") or 0)//3 if pos=="G" else 0,-(r.get("yc") or 0),-3*(r.get("rc") or 0)])
        return p/ap,ap
    nombre_eq=lambda tid:(eq.get(str(tid)) or [""])[0]
    def calidad(pid,tid,pos):   # puntos esperados por partido, mezclados con un previo según el nivel del equipo
        if MX: tier="A" if int(tid) in FAN_MX_TIER["A"] else "B" if int(tid) in FAN_MX_TIER["B"] else "C"
        else: tier="A" if nombre_eq(tid) in FAN_TIER["A"] else "B" if nombre_eq(tid) in FAN_TIER["B"] else "C"
        prior={"A":3.0,"B":2.5,"C":2.0}[tier]
        a,n1=est(H1.get(pid),pos); b,n0=est(H0.get(pid),pos)
        num=prior*3; den=3
        if a is not None: num+=a*n1*1.0; den+=n1
        if b is not None: num+=b*n0*0.7; den+=n0*0.7
        return num/den
    # precio por percentil dentro de su posición (curva cóncava: pocos jugadores caros)
    RANGO={"G":(4.0,6.0),"D":(4.0,7.0),"M":(4.5,11.0),"F":(4.5,12.5)}
    Q={k:calidad(r[0],r[2],r[3]) for k,r in jug.items()}
    for pos,(lo,hi) in RANGO.items():
        ks=sorted([k for k,r in jug.items() if r[3]==pos],key=lambda k:Q[k])
        n=max(1,len(ks)-1)
        for i,k in enumerate(ks):
            if jug[k][4] is None or repreciar:
                jug[k][4]=round((lo+(hi-lo)*(i/n)**2.4)*2)/2
    if repreciar: P["rep_ko"]=1
    # puntos por jornada (las terminadas se guardan y ya no se piden)
    pts=P.get("pts") or {}
    for k in orden:   # todas, para que cada jugador muestre sus puntos reales desde la jornada 1
        x=J[k]
        if k in pts and P.get("j",{}).get(k,{}).get("ok"): x["ok"]=1; continue
        fin=[f for f in G[k] if (f["fixture"].get("status") or {}).get("short") in AF_FIN]
        if not fin: continue
        D=[]
        try:
            for i in range(0,len(fin),20): D+=af("fixtures",ids="-".join(str(f["fixture"]["id"]) for f in fin[i:i+20]))
        except Exception as ex: _pz_err(NOMF+": partidos de "+k,ex); continue
        T={}
        for f in D:
            gl=f.get("goals") or {}; h=f["teams"]["home"]["id"]; a=f["teams"]["away"]["id"]
            rec={h:gl.get("away") or 0,a:gl.get("home") or 0}
            og={}
            for e in f.get("events") or []:
                if e.get("type")=="Goal" and e.get("detail")=="Own Goal" and (e.get("player") or {}).get("id"): og[e["player"]["id"]]=og.get(e["player"]["id"],0)+1
            for Tm in f.get("players") or []:
                tid=Tm["team"]["id"]
                for pl in Tm.get("players") or []:
                    pid=pl["player"]["id"]; r=jug.get(str(pid)); pos=r[3] if r else str(((pl.get("statistics") or [{}])[0].get("games") or {}).get("position") or "M")[:1]
                    if pos not in FAN_PG: pos="M"
                    try: v=_fan_pts(pos,(pl.get("statistics") or [{}])[0] or {},rec.get(tid,1)==0,og.get(pid,0))
                    except Exception as ex: _pz_err(f"{NOMF}: puntos de {pid} en {k}",ex); v=None
                    if v: T[str(pid)]=v
        pts[k]=T
        if x["fin"]: x["ok"]=1
    # bajas (27 oct 2026): lesionados y suspendidos que API-Football reporta para la jornada que viene (o la última)
    try:
        ia=orden.index(actual); fx_b={f for k in orden[max(0,ia-1):ia+1] for f in J[k]["f"]}; baja={}
        for x in af("injuries",league=262 if MX else 2,season=s):
            fid=(x.get("fixture") or {}).get("id"); pid=str((x.get("player") or {}).get("id") or "")
            if fid not in fx_b or not pid: continue
            ts=(x.get("fixture") or {}).get("timestamp") or 0
            if pid not in baja or ts>baja[pid][2]: baja[pid]=[(x["player"].get("reason") or "")[:40],(x["player"].get("type") or "")[:20],ts]
        P["baja"]=baja
    except Exception as ex: _pz_err(NOMF+": bajas",ex)
    P.update(s=s,slug=slug,nom=NOMF,desde=DESDE,al=datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%MZ"),j={k:J[k] for k in orden},eq=eq,
             jug=sorted(jug.values(),key=lambda r:(-r[4],r[1])),pts=pts)
    # tabla general (con la llave de administrador) y jornadas abiertas en Firebase
    sa=os.environ.get('FIREBASE_SA','').strip()
    if sa:
        try:
            import firebase_admin
            from firebase_admin import credentials, firestore
            if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
            db=firestore.client()
            for k in [k for k in orden[desde:] if J[k]["pr"]>ahora][:2]:
                db.collection('fan_jornadas').document(f"{slug}-{k}").set(dict(s=slug,j=k,primero=datetime.fromtimestamp(J[k]["pr"],tz=ZoneInfo("UTC"))))
            U={}
            for d in db.collection('fan_ucl').where('s','==',slug).stream():
                x=d.to_dict() or {}; U.setdefault(x.get("uid"),{})[x.get("j")]=x
            cerradas=[k for k in orden[desde:] if J[k]["pr"]<=ahora]
            tabla={}
            for uid,M in U.items():
                if not uid: continue
                h=hashlib.sha256(uid.encode()).hexdigest()[:12]; prev=None; tot=0; jj={}; alias="Jugador"; ult=None; cam=0; LL={}
                fr=(tab0.get(h) or {}).get("L") or {}
                for k in cerradas:
                    doc=M.get(k)
                    if doc: alias=str(doc.get("a") or alias)[:24]
                    if fr.get(k): lin={"eq":fr[k][0],"c":fr[k][1]}   # ya contada: no cambia aunque después vuelva a guardar
                    else:
                        lin=doc or prev
                        if not lin:   # once guardado para una jornada posterior, pero ANTES de que empezara esta
                            cand=[x for x in M.values() if _fan_ts(x.get("t")) and _fan_ts(x.get("t"))<J[k]["pr"]]
                            if cand: lin=max(cand,key=lambda x:_fan_ts(x.get("t")))
                    if not lin: continue
                    E=[str(i) for i in (lin.get("eq") or [])][:11]; c=str(lin.get("c") or "")
                    p=sum((pts.get(k,{}).get(i) or [0])[0] for i in E)+((pts.get(k,{}).get(c) or [0])[0] if c in E else 0)
                    cam=len(set(E)-set(str(i) for i in (prev or {}).get("eq") or [])) if prev else 0
                    p-=4*max(0,cam-2)
                    jj[k]=p; tot+=p; prev=lin; ult=(E,c); LL[k]=[E,c]
                if not jj and not M: continue
                tabla[h]=dict(a=alias,t=tot,j=jj,eq=ult[0] if ult else None,c=ult[1] if ult else None,L=LL)
                if not jj:   # todavía no juega ninguna jornada: aparece con 0
                    d0=max(M.values(),key=lambda x:x.get("j") or ""); tabla[h].update(a=str(d0.get("a") or "Jugador")[:24])
                if tabla[h]["a"]=="Jugador": tabla[h]["a"]=_alias_uid(db,uid)   # 27 oct 2026: el once no trae nombre → el de su cuenta
            P["tabla"]=tabla
            try:   # Feed de Amigos: puntos de cada jornada terminada en los últimos 6 días
                pub=0
                for uid,M in U.items():
                    if not uid: continue
                    h=hashlib.sha256(uid.encode()).hexdigest()[:12]
                    for k,p in (tabla.get(h,{}).get("j") or {}).items():
                        if not J[k].get("fin") or ahora-J[k]["pr"]>6*86400: continue
                        if _feed_post(db,uid,f"fanr-{slug}-{k}","fan",f"hizo {p} puntos en la {str(J[k].get('n') or k).lower()} del {NOMF}",f"{p} pts",NOMF): pub+=1
                if pub: print(f"Amigos: {pub} resultados del Fantasy publicados")
            except Exception as ex: _pz_err("Amigos: resultados del Fantasy",ex)
            print(f"{NOMF}: {len(tabla)} equipos en la tabla")
        except Exception as ex: _pz_err(NOMF+": Firebase",ex)
    os.makedirs(os.path.dirname(ruta),exist_ok=True)
    json.dump(P,open(ruta,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
    print(f"{NOMF}: {len(jug)} jugadores, {len(eq)} equipos; desde {DESDE}; próxima: {J[actual]['n']}; jornadas con puntos: {[k for k in pts]}")
for _lf in ("ucl","mx"):
    try:
        _fan_ucl(_lf)
    except Exception as ex:
        _pz_err(f"Fantasy {_lf}: no se pudo preparar",ex)

# ----- Reto del día (28 oct 2026) -----
# Cada día una pregunta sobre el partido más atractivo (Champions, Liga MX, grandes de Europa o la NFL): quién gana, si habrá
# más de 2.5 goles, si anotan los dos, el spread o el total de la NFL. Se arma sola en la mañana (y la de mañana desde las
# 6 pm), se cierra cuando empieza el partido y se califica en cuanto termina. docs/datos/reto_dia.json = {d: {fecha: reto}}
# con reto = {tipo, q, k|id, fid, ts, h, a, hn, an, sp, tot, res: None|"a"|"b"|"c"|"x" (anulado)}. Las respuestas van en
# Firestore rd_resp/{fecha}_{uid} = {uid, f, r, t} y solo se aceptan antes de retos_dia/{fecha}.cierre (reglas).
# docs/datos/rd_tabla.json = {s: lunes de esta semana, t: {hash: {a, r: racha actual, m: mejor racha, w: [aciertos, respondidas]}}}.
RD_BIG={2287,2278,2295,2286,2279,2282,541,529,530,33,40,50,42,49,47,505,489,496,157,165,85}
RD_PESO={"ucl":10,"mx":8,"esp":7,"eng":7,"ita":6,"ger":6,"fra":5,"sup":6,"uel":5,"lib":5,"ccc":5,"lgc":5,"cdr":4,"fac":4,"efl":3,"cit":3,"dfb":3,"cdf":3,"por":3,"arg":3,"uecl":3,"sau":2}
def _reto_dia():
    import hashlib
    from datetime import timedelta
    tz=ZoneInfo("America/Mexico_City"); ahora=datetime.now(tz); ruta=os.path.join(aqui,'docs','datos','reto_dia.json')
    try: R=json.load(open(ruta,encoding='utf-8'))
    except Exception: R={}
    Dd=R.get("d") or {}
    FX={}
    for k,(F,_) in (AF_FX.items() if 'AF_FX' in globals() else []):
        for f in F: FX[f["fixture"]["id"]]=(k,f)
    def nfl_ts(s): return datetime.strptime(s['ko'],"%Y-%m-%dT%H:%MZ").replace(tzinfo=ZoneInfo("UTC")).timestamp()
    def candidatos(dia):
        C=[]
        for fid,(k,f) in FX.items():
            ts=f["fixture"]["timestamp"]
            if datetime.fromtimestamp(ts,tz).date()!=dia or (f["fixture"].get("status") or {}).get("short") not in ("NS","TBD") or ts<time.time()+1800: continue
            h,a=f["teams"]["home"],f["teams"]["away"]
            C.append(dict(tipo="fut",k=k,fid=fid,ts=ts,h=h["id"],a=a["id"],hn=h["name"],an=a["name"],p=RD_PESO.get(k,1)+4*(h["id"] in RD_BIG)+4*(a["id"] in RD_BIG)))
        for x in out.get('sched') or []:
            if not x.get('ko') or x.get('hs') is not None: continue
            ts=nfl_ts(x)
            if datetime.fromtimestamp(ts,tz).date()!=dia or ts<time.time()+1800: continue
            # Thanksgiving (4º jueves de noviembre): el reto es de la NFL (el de la noche gana por el +2)
            tg=dia.month==11 and dia.weekday()==3 and 22<=dia.day<=28
            C.append(dict(tipo="nfl",id=x['id'],ts=ts,h=x['h'],a=x['a'],sp=x.get('sp'),tot=x.get('tot'),p=9+(2 if datetime.fromtimestamp(ts,tz).hour>=18 else 0)+(8 if tg else 0),tg=1 if tg else None))
        # Colegial (23 nov 2026): los partidos del ranking también pueden ser el reto (sábados, sobre todo)
        for g in (globals().get('CFB_C') or {}).get('games') or []:
            if g.get('ok') or not g.get('ko') or g.get('tbd') or not (g.get('hr') or g.get('ar')): continue
            try: ts=datetime.fromisoformat(g['ko'].replace('Z','+00:00')).timestamp()
            except Exception: continue
            if datetime.fromtimestamp(ts,tz).date()!=dia or ts<time.time()+1800: continue
            a_,b_=g.get('hr') or 99,g.get('ar') or 99
            C.append(dict(tipo="cfb",id=str(g['id']),ts=ts,h=g['h'],a=g['a'],hn=g['h'],an=g['a'],hr=g.get('hr'),ar=g.get('ar'),
                          p=6+(3 if a_<99 and b_<99 else 0)+(2 if min(a_,b_)<=10 else 0)))
        return sorted(C,key=lambda c:(-c['p'],c['ts']))
    def arma(dia):
        C=candidatos(dia)
        if not C: return None
        c=C[0]; n=dia.toordinal()
        if c["tipo"]=="fut": c["q"]=["gana","goles","ambos"][n%3]
        elif c["tipo"]=="cfb": c["q"]="gana"
        else:
            c["q"]=["spread","total"][n%2]
            if c["q"]=="spread" and not c.get("sp"): c["q"]="gana" if not c.get("tot") else "total"
            if c["q"]=="total" and not c.get("tot"): c["q"]="gana"
        c.pop("p",None); c["res"]=None
        if not c.get("tg"): c.pop("tg",None)
        return c
    nuevos=[]
    for dia in [ahora.date()]+([ahora.date()+timedelta(days=1)] if ahora.hour>=18 else []):
        f=dia.isoformat()
        if f not in Dd:
            c=arma(dia)
            if c: Dd[f]=c; nuevos.append(f)
    # calificar
    FIN=("FT","AET","PEN","AWD","WO"); NULO=("PST","CANC","ABD","SUSP","INT")
    for f,c in Dd.items():
        if c.get("res") is not None: continue
        if c["tipo"]=="fut":
            k,fx=FX.get(c["fid"],(None,None))
            if not fx: continue
            st=(fx["fixture"].get("status") or {}).get("short")
            if st in NULO and time.time()-c["ts"]>86400: c["res"]="x"; continue
            if st not in FIN: continue
            ft=((fx.get("score") or {}).get("fulltime") or {}); G=fx.get("goals") or {}
            gh=ft.get("home") if ft.get("home") is not None else G.get("home"); ga=ft.get("away") if ft.get("away") is not None else G.get("away")
            if gh is None or ga is None: continue
            c["gh"],c["ga"]=gh,ga
            c["res"]={"gana":"a" if gh>ga else "b" if gh==ga else "c","goles":"a" if gh+ga>2.5 else "b","ambos":"a" if gh>0 and ga>0 else "b"}[c["q"]]
        elif c["tipo"]=="cfb":
            g=next((g for g in (globals().get('CFB_C') or {}).get('games') or [] if str(g.get('id'))==c["id"]),None)
            if not g or not g.get('ok') or g.get('hp') is None: continue
            c["gh"],c["ga"]=g['hp'],g['ap']; c["res"]="a" if g['hp']>g['ap'] else "c" if g['ap']>g['hp'] else "x"
        else:
            x=next((s for s in out.get('sched') or [] if s.get('id')==c["id"]),None)
            if not x or x.get('hs') is None: continue
            hs,as_=x['hs'],x['as_']; c["gh"],c["ga"]=hs,as_
            if c["q"]=="spread":
                fav_h=c["sp"]>0; dif=(hs-as_) if fav_h else (as_-hs); ln=abs(c["sp"])
                c["res"]="a" if dif>ln else "b" if dif<ln else "x"
            elif c["q"]=="total": c["res"]="a" if hs+as_>c["tot"] else "b" if hs+as_<c["tot"] else "x"
            else: c["res"]="a" if hs>as_ else "c" if as_>hs else "x"
    desde=(ahora.date()-timedelta(days=35)).isoformat()
    Dd={f:c for f,c in Dd.items() if f>=desde}
    os.makedirs(os.path.dirname(ruta),exist_ok=True)
    json.dump({"al":ahora.strftime("%Y-%m-%dT%H:%M"),"d":Dd},open(ruta,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
    print(f"Reto del día: {len(Dd)} días; nuevos {nuevos}; hoy: {Dd.get(ahora.date().isoformat(),{}).get('q')}")
    sa=os.environ.get('FIREBASE_SA','').strip()
    if not sa: return
    import firebase_admin
    from firebase_admin import credentials, firestore
    if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db=firestore.client()
    for f,c in Dd.items():
        if f>=ahora.date().isoformat(): db.collection('retos_dia').document(f).set(dict(cierre=datetime.fromtimestamp(c["ts"],tz=ZoneInfo("UTC"))))
    # rachas y tabla de la semana
    U={}
    for d in db.collection('rd_resp').where('f','>=',desde).stream():
        x=d.to_dict() or {}
        if x.get("uid") and x.get("f") in Dd: U.setdefault(x["uid"],{})[x["f"]]=x.get("r")
    resueltos=sorted([f for f,c in Dd.items() if c.get("res")],reverse=True)
    lunes=(ahora.date()-timedelta(days=ahora.weekday())).isoformat()
    T={}; pub=0
    for uid,M in U.items():
        r=0; corta=False; m=0; cur=0
        for f in resueltos:
            if Dd[f]["res"]=="x": continue
            ok=M.get(f)==Dd[f]["res"]
            if not corta:
                if ok: r+=1
                else: corta=True
        for f in sorted(resueltos):
            if Dd[f]["res"]=="x": continue
            cur=cur+1 if M.get(f)==Dd[f]["res"] else 0; m=max(m,cur)
        sem=[f for f in resueltos if f>=lunes and Dd[f]["res"]!="x"]
        h=hashlib.sha256(uid.encode()).hexdigest()[:12]
        T[h]=dict(a=_alias_uid(db,uid),r=r,m=m,w=[sum(1 for f in sem if M.get(f)==Dd[f]["res"]),sum(1 for f in sem if f in M)])
        if r in (3,7,14,30) and resueltos:
            try:
                if _feed_post(db,uid,f"rd-racha-{r}-{resueltos[0]}","dia",f"lleva {r} días seguidos atinándole al reto del día",str(r),"Reto del día"): pub+=1
            except Exception as ex: _pz_err("Reto del día: feed",ex)
    json.dump({"s":lunes,"al":ahora.strftime("%Y-%m-%dT%H:%M"),"t":T},open(os.path.join(aqui,'docs','datos','rd_tabla.json'),'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
    print(f"Reto del día: {len(T)} jugadores en la tabla; {pub} rachas publicadas")
try:
    _reto_dia()
except Exception as ex:
    _pz_err("Reto del día",ex)

# ----- Quiniela colegial y Llave del Playoff (23 nov 2026): cfb_juegos.py -----
try:
    if os.environ.get('FIREBASE_SA','') and globals().get('CFB_C'):
        import cfb_juegos
        import firebase_admin
        from firebase_admin import credentials, firestore as _fs
        if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(os.environ['FIREBASE_SA'])))
        _db=_fs.client(); cfb_juegos.corre(CFB_C,_db,lambda uid:_alias_uid(_db,uid),aqui)
except Exception as ex:
    _pz_err("Quiniela colegial",ex)

# ----- Duelos uno contra uno (28 oct 2026) -----
# Firestore duelos/{tipo}-{k}_{uidA}_{uidB} = {u, de, tipo: mx | fan | rd, k, e, n:{uid: nombre}, cierre, est, t}. Cuando termina
# lo que se retó, aquí se escribe res = {p:{uid: puntos}, g: ganador o "" (empate)} y se publica en el feed del ganador
# (o de quien retó, si empataron). mx: aciertos de la jornada (desempate: goles más cercanos), con datos/qmx_tabla.json;
# fan: puntos de la jornada del Fantasy (datos/fan_ucl.json); rd: aciertos en 7 retos del día seguidos desde k.
def _duelos():
    import hashlib
    from datetime import timedelta
    sa=os.environ.get('FIREBASE_SA','').strip()
    if not sa: return
    import firebase_admin
    from firebase_admin import credentials, firestore
    if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db=firestore.client()
    lee=lambda n:(lambda r:json.load(open(r,encoding='utf-8')) if os.path.exists(r) else {})(os.path.join(aqui,'docs','datos',n))
    G,F,R=lee('qmx_tabla.json'),lee('fan_ucl.json'),(lee('reto_dia.json').get("d") or {})
    FM=lee('fan_mx.json')   # 29 oct 2026: duelos del Fantasy Liga MX (clave MXA2026-J16)
    hoy=datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()
    H=lambda uid:hashlib.sha256(uid.encode()).hexdigest()[:12]
    TIPO={"mx":"Quiniela Liga MX","fan":"Fantasy Champions","rd":"Reto del día"}
    hechos=0
    for doc in db.collection('duelos').where('est','==','ok').stream():
        try:
            d=doc.to_dict() or {}
            if d.get("res") or len(d.get("u") or [])!=2: continue
            U=d["u"]; k=str(d.get("k") or ""); tipo=d.get("tipo"); p={}; err=None
            if tipo=="mx":
                s2,j=k.rsplit("-",1)
                J=(G.get("j") or {}).get(j)
                if G.get("s")!=s2 or not J or not J.get("fin"): continue
                p={u:((G.get("t") or {}).get(H(u),{}).get("j",{}).get(j) or [0,None])[0] for u in U}
                err={u:(lambda g:abs(g-J.get("goles",0)) if isinstance(g,(int,float)) else 99)(((G.get("t") or {}).get(H(u),{}).get("j",{}).get(j) or [0,None])[1]) for u in U}
            elif tipo=="fan":
                s2,c=k.split("-",1)
                FF=FM if s2.startswith("MX") else F
                if (FF.get("slug") or f"UCL{FF.get('s')}")!=s2 or not (FF.get("j") or {}).get(c,{}).get("fin"): continue
                p={u:((FF.get("tabla") or {}).get(H(u),{}).get("j") or {}).get(c,0) for u in U}
            elif tipo=="rd":
                d0=datetime.strptime(k,"%Y-%m-%d").date(); dias=[(d0+timedelta(days=i)).isoformat() for i in range(7)]
                if dias[-1]>hoy or any(R.get(f) and not R[f].get("res") for f in dias): continue
                ok=[f for f in dias if R.get(f) and R[f]["res"]!="x"]
                for u in U:
                    a=0
                    for f in ok:
                        x=db.collection('rd_resp').document(f"{f}_{u}").get()
                        if x.exists and (x.to_dict() or {}).get("r")==R[f]["res"]: a+=1
                    p[u]=a
            else: continue
            x,y=U
            g=(x if p[x]>p[y] else y) if p[x]!=p[y] else ((x if err[x]<err[y] else y) if err and err[x]!=err[y] else "")
            doc.reference.update({"res":{"p":p,"g":g}})
            hechos+=1
            n=d.get("n") or {}; nom=lambda u:(str(n.get(u) or "").split(" ")[0] or "su amigo")
            if g:
                o=y if g==x else x
                _feed_post(db,g,f"duelo-{doc.id}","duelo",f"le ganó el duelo a {nom(o)}"+(" en el desempate" if p[g]==p[o] else ""),f"{p[g]}-{p[o]}",f"{'Fantasy Liga MX' if tipo=='fan' and k.startswith('MX') else TIPO.get(tipo,'')} · {d.get('e','')}")
            else:
                de=d.get("de") or x; o=y if de==x else x
                _feed_post(db,de,f"duelo-{doc.id}","duelo",f"empató el duelo con {nom(o)}",f"{p[x]}-{p[y]}",f"{'Fantasy Liga MX' if tipo=='fan' and k.startswith('MX') else TIPO.get(tipo,'')} · {d.get('e','')}")
        except Exception as ex: _pz_err(f"Duelos: {doc.id}",ex)
    print(f"Duelos: {hechos} terminados")
try:
    _duelos()
except Exception as ex:
    _pz_err("Duelos",ex)

# ---------- Historia de tus equipos para el Sufrómetro (28 oct 2026) ----------
# docs/datos/historia_eq.json, lo baja la página solo cuando abres "Últimos años" en el Sufrómetro de Favoritos:
#   mx: torneos desde Apertura 2016 (API-Football: tabla + liguilla) -> [[torneo, {id: [lugar, etapa]}]]; etapa 0 nada,
#       1 liguilla/repechaje, 2 semifinal, 3 final perdida, 4 campeón.  mxt: {id: [último título, títulos, [[final perdida, rival, global]]]}
#       con HIST_MX (toda la historia; los nombres de HIST_MX son los de AF_EQ).
#   eu: {liga: [[temporada, {id: lugar}, equipos]]} desde 2011-12 (Premier, LaLiga, Serie A, Bundesliga, Ligue 1).
#   nfl: {abreviatura: [[año, g, p, e, etapa]]} desde 2011 (nflverse); etapa 0 nada, 1 comodines, 2 divisional,
#       3 final de conferencia, 4 Super Bowl perdido, 5 campeón. nflt: {ab: [último Super Bowl, cuántos, [[año perdido, rival]]]}.
# Lo que ya terminó no se vuelve a pedir (se guarda en el mismo archivo); cada corrida solo pide lo que falta.
# Wikipedia (API de MediaWiki, contenido CC BY-SA 4.0). Se lee el HTML de la página y las tablas "wikitable" se expanden
# a una cuadrícula (rowspan/colspan) para leer las columnas por su encabezado.
WIKI_UA={"User-Agent":"LaPizarra/1.0 (https://lapizarra.mx; hola@lapizarra.mx)","Accept":"application/json"}
def wiki_html(titulo):
    url="https://en.wikipedia.org/w/api.php?"+urllib.parse.urlencode({"action":"parse","format":"json","formatversion":2,"prop":"text","redirects":1,"page":titulo})
    for intento in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers=WIKI_UA),timeout=60) as r: j=json.loads(r.read().decode("utf-8"))
            return (j.get("parse") or {}).get("text") or ""
        except Exception as ex:
            if intento==2: raise
            time.sleep(2+3*intento)
def wiki_tablas(html):
    import lxml.html
    doc=lxml.html.fromstring(html) if html else None
    if doc is None: return []
    for e in doc.xpath('//sup[contains(@class,"reference")]|//style|//span[contains(@class,"sortkey")]'): e.drop_tree()
    T=[]
    for t in doc.xpath('//table[contains(concat(" ",normalize-space(@class)," ")," wikitable ")]'):
        G=[]; pend={}
        for tr in t.xpath('./tr|./thead/tr|./tbody/tr'):
            fila=[]; col=0; celdas=tr.xpath('./th|./td'); i=0
            while i<len(celdas) or col in pend:
                if col in pend:
                    txt,quedan=pend[col]; fila.append(txt)
                    if quedan<=1: del pend[col]
                    else: pend[col]=(txt,quedan-1)
                    col+=1; continue
                c=celdas[i]; i+=1
                txt=re.sub(r"\s+"," ",c.text_content()).strip()
                try: rs=int(c.get("rowspan","1") or 1)
                except Exception: rs=1
                try: cs=int(c.get("colspan","1") or 1)
                except Exception: cs=1
                for _ in range(max(1,min(cs,30))):
                    fila.append(txt)
                    if rs>1: pend[col]=(txt,rs-1)
                    col+=1
            if fila: G.append(fila)
        if G: T.append(G)
    return T
NBA_WIKI={"ATL":"Atlanta Hawks","BOS":"Boston Celtics","BKN":"Brooklyn Nets","CHA":"Charlotte Hornets","CHI":"Chicago Bulls","CLE":"Cleveland Cavaliers",
  "DAL":"Dallas Mavericks","DEN":"Denver Nuggets","DET":"Detroit Pistons","GSW":"Golden State Warriors","HOU":"Houston Rockets","IND":"Indiana Pacers",
  "LAC":"Los Angeles Clippers","LAL":"Los Angeles Lakers","MEM":"Memphis Grizzlies","MIA":"Miami Heat","MIL":"Milwaukee Bucks","MIN":"Minnesota Timberwolves",
  "NOP":"New Orleans Pelicans","NYK":"New York Knicks","OKC":"Oklahoma City Thunder","ORL":"Orlando Magic","PHI":"Philadelphia 76ers","PHX":"Phoenix Suns",
  "POR":"Portland Trail Blazers","SAC":"Sacramento Kings","SAS":"San Antonio Spurs","TOR":"Toronto Raptors","UTA":"Utah Jazz","WAS":"Washington Wizards"}
def nba_etapa(tx):
    t=(tx or "").lower()
    if re.search(r"won (the )?(nba )?finals",t): return 5
    if re.search(r"lost (the )?(nba )?finals",t): return 4
    if re.search(r"lost (the )?(conference|division) finals",t): return 3
    if re.search(r"lost (the )?(conference|division) semifinals",t): return 2
    if re.search(r"lost (the )?first round",t): return 1
    return 0
def _historia_wiki(H,hoy):
    # NBA: "List of <equipo> seasons" (una tabla con todas las temporadas). Temporada terminada = la que acabó en junio.
    ult_nba=hoy.year-1 if hoy.month>=7 else hoy.year-2   # oct 2026 -> 2025-26
    N=H.setdefault('nba',{})
    for ab,eq in NBA_WIKI.items():
        L=N.get(ab) or []
        if L and int(L[-1][0][:4])>=ult_nba: continue
        try: T=wiki_tablas(wiki_html(f"List of {eq} seasons"))
        except Exception as ex: print("Historia NBA",ab,ex); continue
        if not T: continue
        G=max(T,key=len); lim=lambda x:re.sub(r"\[.*?\]","",x).strip().lower()
        # encabezado de una o dos filas (Hawks, Blazers, Raptors: "Regular season" arriba y W / L abajo)
        h0=[lim(x) for x in G[0]]; h1=[lim(x) for x in G[1]] if len(G)>1 and not re.match(r"\d{4}",G[1][0] if G[1] else "") else []
        col=lambda pred:next((i for i in range(max(len(h0),len(h1))) if (i<len(h1) and pred(h1[i])) or (i<len(h0) and pred(h0[i]) and not (i<len(h1) and h1[i]!=h0[i] and h1[i]))),None)
        iw=col(lambda x:x in ("w","wins")); il=col(lambda x:x in ("l","losses")); ip=col(lambda x:x.startswith("playoff"))
        if iw is None or il is None: print("Historia NBA: columnas",ab,hd[:12]); continue
        R=[]
        for f in G[1:]:
            m=re.match(r"(\d{4})[–-](\d{2})",f[0] if f else "")
            if not m or not (2011<=int(m.group(1))<=ult_nba) or len(f)<=max(iw,il): continue
            try: w,l=int(re.sub(r"\D","",f[iw])),int(re.sub(r"\D","",f[il]))
            except Exception: continue
            R.append([f"{m.group(1)}-{m.group(2)}",w,l,nba_etapa(f[ip] if ip is not None and ip<len(f) else "")])
        if R: N[ab]=R
        time.sleep(0.3)
    # F1: "<año> Formula One World Championship" -> tablas de pilotos y constructores (lugar final)
    ult_f1=hoy.year-1 if hoy.month>=12 else hoy.year-1
    FC=H.setdefault('f1c',{}); FD=H.setdefault('f1d',{})
    for Y in range(2011,ult_f1+1):
        if str(Y) in FC and str(Y) in FD: continue
        try: T=wiki_tablas(wiki_html(f"{Y} Formula One World Championship"))
        except Exception as ex: print("Historia F1",Y,ex); continue
        for G in T:
            hd=" | ".join(G[0]).lower()
            if not hd.startswith("pos") or "points" not in hd: continue
            dest=FC if "constructor" in G[0][1].lower() else FD if "driver" in G[0][1].lower() else None
            if dest is None or str(Y) in dest: continue
            P={}
            for f in G[1:]:
                if len(f)<2 or not re.fullmatch(r"\d{1,2}",f[0].strip()): continue
                nom=re.sub(r"\s+"," ",f[1]).strip()
                if nom and nom not in P: P[nom]=int(f[0])
            if len(P)>=5: dest[str(Y)]=P
        time.sleep(0.3)
    print(f"Historia Wikipedia: {len(N)} equipos NBA, F1 {len(FC)} temporadas de constructores y {len(FD)} de pilotos")

def _historia_eq():
    ruta=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos','historia_eq.json')
    try: H=json.load(open(ruta,encoding='utf-8'))
    except Exception: H={}
    if H.get('v')!=2: H['mx']=[]   # v2: el play-in ya no cuenta como semifinal; se vuelven a armar los torneos de Liga MX
    H.setdefault('mx',[]); H.setdefault('eu',{}); H['v']=2
    hoy=datetime.now(ZoneInfo("America/Mexico_City"))
    if AFK:
        # --- Liga MX: temporada Y = Apertura Y + Clausura Y+1 ---
        ya={t for t,_ in H['mx']}
        for Y in range(2016,hoy.year+1):
            if f"Apertura {Y}" in ya and (f"Clausura {Y+1}" in ya or Y+1>hoy.year): continue
            try:
                st=af("standings",league=262,season=Y); fx=af("fixtures",league=262,season=Y)
            except Exception as ex: print("Historia MX:",Y,ex); continue
            grupos=(st[0]["league"]["standings"] if st else [])
            for torneo,anio in (("Apertura",Y),("Clausura",Y+1)):
                nom=f"{torneo} {anio}"
                if nom in ya: continue
                g=next((x for x in grupos if x and torneo.lower() in str(x[0].get("group","")).lower()),None)
                F=[f for f in fx if str(f["league"]["round"]).startswith(torneo)]
                ronda=lambda f: str(f["league"]["round"]).split(" - ",1)[-1]
                fin=[f for f in F if re.search(r"^Finals?$",ronda(f),re.I)]
                if not g:   # API-Football no trae la tabla de algunos torneos (Apertura 2025): se calcula con los partidos
                    T={}
                    for f in F:
                        if not re.fullmatch(r"\d+",ronda(f)) or f["fixture"]["status"]["short"] not in AF_FIN: continue
                        gh,ga=f["goals"]["home"] or 0,f["goals"]["away"] or 0
                        for lado,gf,gc in (("home",gh,ga),("away",ga,gh)):
                            k=f["teams"][lado]["id"]; x=T.setdefault(k,[0,0,0]); x[0]+=3 if gf>gc else 1 if gf==gc else 0; x[1]+=gf-gc; x[2]+=gf
                    if len(T)<10: continue
                    g=[{"team":{"id":k},"rank":i+1} for i,(k,_) in enumerate(sorted(T.items(),key=lambda z:(-z[1][0],-z[1][1],-z[1][2])))]
                hecho=len(fin)>=2 and all(f["fixture"]["status"]["short"] in AF_FIN for f in fin)
                if not hecho and not (torneo=="Clausura" and anio==2020 and g): continue   # Clausura 2020 se canceló (pandemia): sin campeón
                E={str(r["team"]["id"]):[r["rank"],0] for r in g}
                for f in F:
                    rd=ronda(f)
                    if re.fullmatch(r"\d+",rd): continue
                    et=2 if re.search(r"semi",rd,re.I) and not re.search(r"play.?in",rd,re.I) else 1
                    for lado in ("home","away"):
                        k=str(f["teams"][lado]["id"])
                        if k in E: E[k][1]=max(E[k][1],et)
                if hecho:
                    a={}
                    for f in fin:
                        for lado,otro in (("home","away"),("away","home")):
                            k=str(f["teams"][lado]["id"]); a[k]=a.get(k,0)+(f["goals"][lado] or 0)
                    ks=list(a)
                    if len(ks)==2:
                        x,y=ks; gana=x if a[x]>a[y] else y if a[y]>a[x] else None
                        if gana is None:
                            ult=max(fin,key=lambda f:f["fixture"]["timestamp"]); pe=ult.get("score",{}).get("penalty") or {}
                            if pe.get("home") is not None: gana=str(ult["teams"]["home" if pe["home"]>pe["away"] else "away"]["id"])
                        for k in ks:
                            if k in E: E[k][1]=4 if k==gana else 3
                H['mx'].append([nom,E]); ya.add(nom)
        orden=lambda t:(int(t.split()[1]),0 if t.startswith("Clausura") else 1)
        H['mx'].sort(key=lambda x:orden(x[0]))
        # --- Europa ---
        for lid in (39,140,135,78,61):
            L=H['eu'].setdefault(str(lid),[]); ya={t for t,*_ in L}
            ult=hoy.year-1 if hoy.month>=8 else hoy.year-2   # última temporada ya terminada (ej. oct 2026 -> 2025-26)
            for Y in range(2011,ult+1):
                t=f"{Y}-{str(Y+1)[2:]}"
                if t in ya: continue
                try: st=af("standings",league=lid,season=Y)
                except Exception as ex: print("Historia",lid,Y,ex); continue
                g=(st[0]["league"]["standings"][0] if st and st[0]["league"]["standings"] else [])
                if not g: continue
                L.append([t,{str(r["team"]["id"]):r["rank"] for r in g},len(g)])
            L.sort(key=lambda x:x[0])
    # --- Copas internacionales (28 oct 2026): Champions (2), Europa League (3), Conference League (848), Concachampions (16)
    # int: {liga: {temporada: {id: etapa}}}; etapa 1 fase de grupos/liga o playoff, 2 octavos, 3 cuartos, 4 semis,
    # 5 final perdida, 6 campeón. Solo temporadas con la final ya jugada. UEFA "2011-12"; Concacaf por año de la final.
    if AFK:
        I=H.setdefault('int',{})
        for lid,desde in ((2,2011),(3,2014),(848,2021),(16,2016)):
            C=I.setdefault(str(lid),{}); hechos=set(H.setdefault('int_ok',{}).setdefault(str(lid),[]))
            for Y in range(desde,hoy.year+1):
                if Y in hechos: continue
                try: fx=af("fixtures",league=lid,season=Y)
                except Exception as ex: print("Historia copas",lid,Y,ex); continue
                fin=[f for f in fx if re.fullmatch(r"Finals?",str(f["league"]["round"]),re.I)]
                if not fin or not all(f["fixture"]["status"]["short"] in AF_FIN for f in fin): continue
                E={}
                def pon(k,et): E[k]=max(E.get(k,0),et)
                for f in fx:
                    rd=str(f["league"]["round"])
                    if re.search(r"qualif|preliminary",rd,re.I) or (re.fullmatch(r"Play-offs",rd,re.I) and lid!=16): continue
                    et=4 if re.search(r"semi",rd,re.I) else 3 if re.search(r"quarter",rd,re.I) else 2 if re.search(r"8th|round of 16",rd,re.I) else 5 if re.fullmatch(r"Finals?",rd,re.I) else 1
                    for lado in ("home","away"): pon(str(f["teams"][lado]["id"]),et)
                # campeón: final a un partido (winner) o a dos (global y penales)
                a={}
                for f in fin:
                    for lado in ("home","away"): a[str(f["teams"][lado]["id"])]=a.get(str(f["teams"][lado]["id"]),0)+(f["goals"][lado] or 0)
                gana=None
                if len(fin)==1:
                    f=fin[0]; gana=str(f["teams"]["home"]["id"]) if f["teams"]["home"].get("winner") else str(f["teams"]["away"]["id"]) if f["teams"]["away"].get("winner") else None
                elif len(a)==2:
                    x,y=list(a); gana=x if a[x]>a[y] else y if a[y]>a[x] else None
                    if gana is None:
                        u=max(fin,key=lambda f:f["fixture"]["timestamp"]); gana=str(u["teams"]["home"]["id"]) if u["teams"]["home"].get("winner") else str(u["teams"]["away"]["id"]) if u["teams"]["away"].get("winner") else None
                if gana: E[gana]=6
                anio=datetime.fromtimestamp(max(f["fixture"]["timestamp"] for f in fin)).year
                C[f"{Y}-{str(Y+1)[2:]}" if lid!=16 else str(anio)]=E
                H['int_ok'][str(lid)].append(Y)
    # --- títulos de la Liga MX con HIST_MX (toda la historia) ---
    nid={v[0]:str(k) for k,v in AF_EQ.items()}; mxt={}
    for (t,c,sub,fin,*_r) in HIST_MX:
        if c in nid: x=mxt.setdefault(nid[c],["",0,[]]); x[0]=t; x[1]+=1
        if sub in nid: mxt.setdefault(nid[sub],["",0,[]])[2].append([t,c,fin])
    H['mxt']=mxt
    # --- NFL ---
    try:
        AB={"OAK":"LV","SD":"LAC","STL":"LA"}
        ult=int(out['season'])-1
        sc=nfl.load_schedules(list(range(2011,ult+1))).to_pandas()
        sc=sc[sc.result.notna()]
        R={}
        for r in sc.itertuples():
            y=int(r.season); h=AB.get(r.home_team,r.home_team); a=AB.get(r.away_team,r.away_team); hs,as_=r.home_score,r.away_score
            for eq,gf,gc in ((h,hs,as_),(a,as_,hs)):
                x=R.setdefault(eq,{}).setdefault(y,[y,0,0,0,0])
                if r.game_type=="REG": x[1 if gf>gc else 2 if gf<gc else 3]+=1
                else:
                    et={"WC":1,"DIV":2,"CON":3,"SB":4}.get(r.game_type,0)
                    if r.game_type=="SB" and gf>gc: et=5
                    x[4]=max(x[4],et)
        H['nfl']={k:[v[y] for y in sorted(v)] for k,v in R.items()}
        nick={a:str(teams.loc[a].team_nick) for a in teams.index}
        def ab_de(nombre):
            n=str(nombre or "")
            if n.startswith("Washington"): return "WAS"
            for a,k in nick.items():
                if a in ("OAK","SD","STL","LAR"): continue
                if n.endswith(" "+k) or n==k: return a
            return None
        nflt={}
        for (t,c,sub,fin,*_r) in HIST_NFL:
            if not str(fin).startswith("Super Bowl"): continue
            ac,asb=ab_de(c),ab_de(sub)
            if ac: x=nflt.setdefault(ac,["",0,[]]); x[0]=t; x[1]+=1
            if asb: nflt.setdefault(asb,["",0,[]])[2].append([t,c])
        H['nflt']=nflt
    except Exception as ex: _pz_err("Historia NFL",ex)
    # --- NBA y F1 desde Wikipedia (28 oct 2026; licencia CC BY-SA: la página da el crédito) ---
    try: _historia_wiki(H,hoy)
    except Exception as ex: _pz_err("Historia Wikipedia",ex)
    json.dump(H,open(ruta,'w',encoding='utf-8'),ensure_ascii=False,separators=(',',':'))
    print(f"Historia de equipos: {len(H['mx'])} torneos de Liga MX, {sum(len(v) for v in H['eu'].values())} temporadas de Europa, {len(H.get('nfl',{}))} equipos NFL")
try:
    _historia_eq()
except Exception as ex:
    _pz_err("Historia de equipos",ex)

# ---------- Página ligera (5 oct 2026) ----------
# Lo que solo usan algunas secciones sale de la página principal a docs/datos/paq_<nombre>.json; la página lo baja
# la primera vez que lo necesita (Estadísticas, detalle de un partido NFL, Quiniela, Fantasy, fotos, Historia).
# OJO: 'out' no se toca (más abajo se sigue usando out['ffw'] para El Pizarrón); D es una copia sin esas claves.
PAQUETES={"stats":["qb","rec","rush","def","teams"],"box":["box"],"previa":["h2h","starters"],
          "fantasy":["fantasy","sleeper","ffw"],"fotos":["wd_photos","wd_photos_q"],"historia":["historia"],"goleo":["bota"]}
# Respaldo de lo que sale de API-Football (29 oct 2026): el 28 oct se acabaron los pedidos y la quiniela de Liga MX, la portada
# de fútbol y el goleo se quedaron vacíos varias corridas seguidas (cada una copiaba de la anterior, que ya estaba vacía).
# Ahora cada corrida buena guarda esas claves en docs/datos/respaldo_af.json; si una corrida sale sin API-Football (o con
# mucho menos de lo normal), las toma de ahí. "hoy" solo si el respaldo es del mismo día.
AF_CLAVES=["qmx","eq_info","fav_eq","goleo","inter_on","sel_conv","sel_plantel","hoy"]
try:
    _rr=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos','respaldo_af.json')
    _hoy=datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()
    _degr=AF_AGOTADO[0] or ('AF_FX' in globals() and not AF_FX.get('mx'))
    if _degr:
        _R=json.load(open(_rr,encoding='utf-8')); _rec=[]
        for k in AF_CLAVES:
            if k not in _R or (k=="hoy" and _R.get("_f")!=_hoy): continue
            if not out.get(k) or len(json.dumps(out[k]))<0.3*len(json.dumps(_R[k])): out[k]=_R[k]; _rec.append(k)
        print(f"API-Football incompleto: se tomaron del respaldo {_rec}")
    else:
        _R={k:out[k] for k in AF_CLAVES if out.get(k)}; _R["_f"]=_hoy
        json.dump(_R,open(_rr,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
except Exception as ex: _pz_err("Respaldo de API-Football",ex)
# Si API-Football se quedó sin pedidos, lo que no se pudo armar se toma de la página anterior (y de sus paquetes)
if AF_AGOTADO[0]:
    try:
        _aq=os.path.dirname(os.path.abspath(__file__)); _ant=open(os.path.join(_aq,'docs','index.html'),encoding='utf-8').read()
        _m=re.search(r"^const D = (.*);$",_ant,re.M); _old=json.loads(_m.group(1)) if _m else {}
        for _n in PAQUETES:
            try: _old.update(json.load(open(os.path.join(_aq,'docs','datos',f'paq_{_n}.json'),encoding='utf-8')))
            except Exception: pass
        _rec=[k for k,v in _old.items() if k not in ('paq','hist_n') and (k not in out or out[k] in (None,{},[],""))]
        for k in _rec: out[k]=_old[k]
        print(f"API-Football sin pedidos: {len(_rec)} datos se tomaron de la página anterior ({', '.join(_rec[:12])}{'…' if len(_rec)>12 else ''})")
    except Exception as ex: _pz_err("Copia de la página anterior",ex)
D_out=dict(out)
try:
    _carp=os.path.join(os.path.dirname(os.path.abspath(__file__)),'docs','datos'); os.makedirs(_carp,exist_ok=True)
    _v=datetime.now(ZoneInfo("America/Mexico_City")).strftime("%Y%m%d%H%M")
    D_out['paq']={'v':_v}; D_out['hist_n']={k:len(v) for k,v in (out.get('historia') or {}).items()}
    _tam=[]
    for _n,_ks in PAQUETES.items():
        _txt=json.dumps({k:out.get(k) for k in _ks},ensure_ascii=False,allow_nan=False,separators=(',',':'))
        with open(os.path.join(_carp,f'paq_{_n}.json'),'w',encoding='utf-8') as _f: _f.write(_txt)
        for k in _ks: D_out.pop(k,None)
        D_out['paq'][_n]=len(_txt.encode()); _tam.append(f"{_n} {len(_txt.encode())//1024} KB")
    print("Página ligera: paquetes aparte → "+", ".join(_tam))
except Exception as ex:
    print("Página ligera: no se pudieron separar los paquetes (todo va dentro de la página):",ex); D_out=dict(out)
data=json.dumps(D_out,ensure_ascii=False,allow_nan=False,separators=(',',':'))
aqui=os.path.dirname(os.path.abspath(__file__))
notas=json.load(open(os.path.join(aqui,'notas.json'),encoding='utf-8'))
notas_js=json.dumps([[n['jugador'],n['posicion'],n['equipo'],n['texto']] for n in notas['notas']],ensure_ascii=False)
# ---------- Grupos de quiniela: partidos oficiales en Firebase ----------
# Las reglas de Firestore usan estos documentos para cerrar cada pick cuando empieza su partido y para no
# dejar ver los picks ajenos antes de que arranque la semana. Doc: partidos_semana/{temporada}-{semana} =
# {temporada, w, primero (primer kickoff), games: {"VIS@LOC": {a, h, ko, L}}}. L = ventaja del local (como ESPN Pick'em).
# Semana de ESPN Pick'em: su línea (la misma que ve la Quiniela). Otras semanas: línea de nflverse.
# Partidos que ya empezaron no se tocan (su kickoff y su línea quedan fijos). Necesita el secreto FIREBASE_SA
# (llave de servicio de Firebase en JSON); sin él, no se sube nada y la página sigue igual.
def _fb_partidos():
    sa=os.environ.get('FIREBASE_SA','').strip()
    if not sa:
        print("Grupos: no hay secreto FIREBASE_SA; no se suben los partidos a Firebase"); return
    import firebase_admin
    from firebase_admin import credentials, firestore
    from datetime import timezone as _tz
    if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db=firestore.client(); ahora=datetime.now(_tz.utc); fx={"WSH":"WAS","LAR":"LA"}; sem={}
    pk=out.get('pickem') or {}; pw=(pk.get('currentScoringPeriod') or {}).get('id')
    if pw:
        for p in pk.get('propositions',[]):
            O=p.get('possibleOutcomes') or []
            A=next((o for o in O if o.get('subType')=='AWAY'),None); H=next((o for o in O if o.get('subType')=='HOME'),None)
            if not A or not H or p.get('spread') is None or not p.get('date'): continue
            a=fx.get(A['abbrev'],A['abbrev']); h=fx.get(H['abbrev'],H['abbrev'])
            sem.setdefault(int(pw),{})[f"{a}@{h}"]=dict(a=a,h=h,ko=datetime.fromtimestamp(p['date']/1000,tz=_tz.utc),L=float(p['spread']))
    if LQ:   # línea propia: se sube con la hora de inicio de nflverse
        sem={}
        for g in sched:
            k_=f"{g['a']}@{g['h']}"
            if g['w']==LQ['w'] and k_ in LQ['g'] and g.get('ko'):
                sem.setdefault(LQ['w'],{})[k_]=dict(a=g['a'],h=g['h'],ko=datetime.strptime(g['ko'],"%Y-%m-%dT%H:%MZ").replace(tzinfo=_tz.utc),L=LQ['g'][k_])
    gw=out.get('gweek') or 0
    for w in (gw,gw+1):
        if not w or w in sem: continue
        for g in sched:
            if g['w']!=w or not g.get('ko') or g.get('tbd'): continue
            ko=datetime.strptime(g['ko'],"%Y-%m-%dT%H:%MZ").replace(tzinfo=_tz.utc)
            sem.setdefault(w,{})[f"{g['a']}@{g['h']}"]=dict(a=g['a'],h=g['h'],ko=ko,L=(-g['sp'] if g.get('sp') is not None else None))
    # Proyecciones de la semana (consenso de FantasyPros) para el periódico de las ligas: se guardan cada día y
    # quedan las de antes de que se jueguen los partidos. Solo las lee periodico.py (con la llave de servicio).
    F=out.get('ffw')
    if F and F.get('p'):
        db.collection('proyecciones').document(f"{out['season']}-{F['w']}").set(dict(w=F['w'],fecha=F.get('fecha'),
            p={k:v[2] for k,v in F['p'].items() if v[2] is not None}))
        print(f"Periódico: proyecciones de la semana {F['w']} guardadas ({len(F['p'])} jugadores)")
    for w,G in sem.items():
        ref=db.collection('partidos_semana').document(f"{out['season']}-{w}")
        pd_=ref.get().to_dict() or {}; prev=pd_.get('games',{})
        if prev and pd_.get('primero') and pd_['primero']<=ahora:
            continue        # la semana ya empezó (normalmente el jueves): sus líneas quedan fijas para todos los partidos
        for k,v in prev.items():                      # lo que ya empezó se queda como estaba
            if v.get('ko') and v['ko']<=ahora: G[k]=v
        if not G: continue
        ref.set(dict(temporada=out['season'],w=w,primero=min(v['ko'] for v in G.values()),games=G))
        print(f"Grupos: semana {w} en Firebase ({len(G)} partidos)")
try:
    _fb_partidos()
except Exception as ex:
    print("Grupos: no se pudieron subir los partidos a Firebase:",ex)

# ----- La Quinteta (NBA): tabla general (15 oct 2026) -----
# GitHub es el árbitro: lee la quinteta de cada cuenta (usuarios/{uid}.q5["2027"] = {eq, d, a}) con la llave de administrador
# y publica docs/datos/q5.json = {temp, cerrado, al, e: {hash: {a: nombre en la tabla, eq: [5], d: desde cuándo cuentan, g: gasto}}}.
# hash = primeros 12 caracteres del sha256 del uid (la página lo calcula igual para encontrarte a ti y a tus grupos;
# en el archivo, que es público, no van ni uid ni correo). Antes del primer partido se toma lo que haya en la cuenta.
# La primera corrida después del cierre acepta lo guardado (cerrado pasa a true); de ahí en adelante las quintetas
# quedan congeladas (los cambios mensuales llegan en diciembre) y las nuevas cuentan desde el día en que GitHub las ve.
Q5_PRECIO={"OKC":61,"SAS":60,"NYK":53,"BOS":52,"PHI":51,"DEN":50,"DET":50,"CLE":49,"HOU":49,"MIN":49,"LAL":47,"MIA":47,"TOR":46,"IND":45,
           "ATL":44,"ORL":44,"POR":44,"PHX":41,"CHA":40,"GSW":40,"UTA":36,"WAS":36,"DAL":35,"CHI":30,"MEM":29,"NOP":28,"LAC":28,"MIL":27,"BKN":25,"SAC":21}
Q5_TEMP, Q5_INICIO, Q5_PRESUP = "2027", "2026-10-20", 210
Q5_CIERRE = datetime(2026,10,20,19,0,tzinfo=ZoneInfo("UTC"))
Q5_CAMBIOS = "2026-12-01"   # desde aquí, 1 cambio de 1 equipo por mes (el nuevo cuenta desde el día siguiente)   # primer partido según ESPN (1:00 pm CDMX); si se mueve, igual cierra antes
def _q5():
    import hashlib, re as _re
    ruta=os.path.join(aqui,'docs','datos','q5.json')
    try: prev=json.load(open(ruta,encoding='utf-8'))
    except Exception: prev={}
    if str(prev.get('temp'))!=Q5_TEMP: prev={}
    sa=os.environ.get('FIREBASE_SA','').strip()
    if not sa: print("La Quinteta: no hay secreto FIREBASE_SA; no se actualiza la tabla"); return
    import firebase_admin
    from firebase_admin import credentials, firestore
    if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
    db=firestore.client(); ahora=datetime.now(ZoneInfo("UTC")); hoy=datetime.now(ZoneInfo("America/Mexico_City")).date().isoformat()
    abierto=ahora<Q5_CIERRE; primera=not abierto and not prev.get('cerrado'); E_prev=prev.get('e') or {}; E={}
    for doc in db.collection('usuarios').stream():
        x=((doc.to_dict() or {}).get('q5') or {}).get(Q5_TEMP) or {}
        h=hashlib.sha256(doc.id.encode()).hexdigest()[:12]
        congelada=not abierto and not primera and h in E_prev           # ya en la tabla: se queda igual aunque cambie la cuenta
        eq=[k for k in (x.get('eq') or []) if k in Q5_PRECIO]
        if not congelada and (len(eq)!=5 or len(set(eq))!=5 or sum(Q5_PRECIO[k] for k in eq)>Q5_PRESUP): continue
        alias=_re.sub(r"[<>\"&]","",str(x.get('a') or "")).strip()[:24] or (E_prev.get(h) or {}).get('a') or "Jugador"
        d=str(x.get('d') or hoy)[:10]
        if abierto: e=dict(eq=eq,d=Q5_INICIO)
        elif primera: e=dict(eq=eq,d=max(d,Q5_INICIO))
        elif congelada:
            P=E_prev[h]; e={k:P[k] for k in ('eq','d','p','c') if P.get(k)}
            # Cambio del mes (28 oct 2026): 1 equipo distinto, dentro del presupuesto, desde el 1 de diciembre y uno por mes.
            # Se guarda el tramo anterior en p = [[equipos, desde, hasta], ...]; la página suma las victorias de cada tramo.
            mes=hoy[:7]
            if (hoy>=Q5_CAMBIOS and P.get('c')!=mes and len(eq)==5 and len(set(eq))==5 and sum(Q5_PRECIO[k] for k in eq)<=Q5_PRESUP
                    and len(set(eq)&set(P['eq']))==4):
                dn=max(d,hoy)
                e=dict(eq=eq,d=dn,p=(P.get('p') or [])+[[P['eq'],P['d'],dn]],c=mes)
                print(f"La Quinteta: cambio de {sorted(set(P['eq'])-set(eq))} por {sorted(set(eq)-set(P['eq']))} desde {dn}")
        else: e=dict(eq=eq,d=max(d,hoy))                                      # nueva: desde hoy
        e['a']=alias; e['g']=sum(Q5_PRECIO[k] for k in e['eq']); E[h]=e
    T={"temp":Q5_TEMP,"cerrado":not abierto,"al":ahora.strftime("%Y-%m-%dT%H:%MZ"),"e":E}
    os.makedirs(os.path.dirname(ruta),exist_ok=True)
    json.dump(T,open(ruta,'w',encoding='utf-8'),ensure_ascii=False,separators=(",",":"))
    print(f"La Quinteta: {len(E)} quinteta{'' if len(E)==1 else 's'} en la tabla"+(" (abierta hasta el primer partido)" if abierto else " (cerrada)"))
try:
    _q5()
except Exception as ex:
    print("La Quinteta: no se pudo actualizar la tabla:",ex)


# Recuperación de una sola vez (bug del 5 oct 2026): hasta ese día ningún pick llegaba a los grupos (la hoja de la
# semana nunca se creaba). Los picks sí estaban en la cuenta de cada quien (usuarios/{uid}.picks), así que GitHub los
# copia a los grupos con su llave de administrador: solo las semanas de RECUPERAR, solo partidos que ya empezaron
# (los abiertos los sube la página), solo si la persona ya estaba en el grupo cuando empezó el partido y sin pisar
# nada que ya exista. Se puede correr las veces que sea: lo que ya está no se vuelve a copiar.
RECUPERAR={2026:[4]}
def _fb_recupera(db=None):
    sems=RECUPERAR.get(S,[])
    if not sems: return
    if db is None:
        sa=os.environ.get('FIREBASE_SA','').strip()
        if not sa: return
        import firebase_admin
        from firebase_admin import credentials, firestore
        if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(sa)))
        db=firestore.client()
    from datetime import timezone as _tz
    ahora=datetime.now(_tz.utc); cuentas={}
    grupos=[gd.id for gd in db.collection('grupos').stream()]
    for w in sems:
        sd=db.collection('partidos_semana').document(f"{S}-{w}").get().to_dict()
        if not sd or not sd.get('games'): continue
        games=sd['games']; n=hojas=0
        for g in grupos:
            for md in db.collection('grupos').document(g).collection('miembros').stream():
                uid=md.id; unido=(md.to_dict() or {}).get('unido')
                if uid not in cuentas:
                    cuentas[uid]=((db.collection('usuarios').document(uid).get().to_dict() or {}).get('picks') or {})
                P=(cuentas[uid].get(str(S)) or {}).get(str(w)) or {}
                if not P: continue
                ref=db.collection('grupos').document(g).collection('picks').document(f"{uid}_{w}")
                cur=ref.get().to_dict() or {}; add={}
                for k,v in games.items():
                    G=P.get(k) or {}
                    if k in cur or not G or not v.get('ko') or v['ko']>ahora: continue
                    if unido and unido>=v['ko']: continue          # se unió después de que empezó ese partido
                    val={}
                    if isinstance(G.get('ats'),dict) and G['ats'].get('t'): val['ats']=G['ats']['t']
                    if isinstance(G.get('su'),dict) and G['su'].get('t'): val['su']=G['su']['t']
                    if isinstance(G.get('tb'),int) and not isinstance(G.get('tb'),bool) and 0<=G['tb']<=150: val['tb']=G['tb']
                    if val: add[k]=val
                if add:
                    base={} if cur else dict(uid=uid,w=w,temporada=S,ultimo=sorted(add)[-1])
                    ref.set({**base,**add},merge=True); n+=len(add); hojas+=1
        print(f"Grupos: recuperación de la semana {w}: {n} picks copiados de las cuentas a {hojas} hojas de grupo")
try:
    _fb_recupera()
except Exception as ex:
    print("Grupos: no se pudo hacer la recuperación:",ex)

# Google Analytics: google_analytics.txt con el ID de medición (G-XXXXXXX). Es público por diseño.
def _ga_id():
    import re as _re
    ruta=os.path.join(aqui,'google_analytics.txt')
    if not os.path.exists(ruta):
        print("Analytics: no hay google_analytics.txt; no se mide"); return ""
    m=_re.search(r'G-[A-Z0-9]{4,}',open(ruta,encoding='utf-8').read().upper())
    print(f"Analytics: {m.group(0)}" if m else "Analytics: google_analytics.txt no tiene un ID tipo G-XXXXXXX; no se mide")
    return m.group(0) if m else ""
try:
    ga_id=_ga_id()
except Exception as ex:
    print("Analytics: no se pudo leer google_analytics.txt:",ex); ga_id=""
_tpl=open(os.path.join(aqui,'template.html'),encoding='utf-8').read()
# Página más rápida (23 nov 2026): el código (≈1 MB) va en un archivo aparte, docs/app/app.<huella>.js. Solo cambian cuando cambia template.html, así que el celular los guarda y en las siguientes visitas solo baja los datos
# del día (≈80 KB comprimido en vez de ≈440 KB). El nombre lleva una huella del contenido: si cambia, es otro archivo y nunca
# se mezcla código viejo con datos nuevos. Se guardan las últimas versiones para quien tenga la página vieja abierta.
# 2 dic 2026: el código se comprime con terser (quita comentarios y espacios, acorta nombres internos): de ~410 a ~340 KB
# comprimidos, ~0.4 s menos la primera vez en un celular con 4G lento. Solo corre cuando cambia el código (el nombre del
# archivo sale de la huella del código original). Si terser o node fallan, se usa el código tal cual.
def _minifica(js):
    import subprocess, tempfile
    try:
        d=tempfile.mkdtemp(); src=os.path.join(d,'a.js'); dst=os.path.join(d,'a.min.js')
        open(src,'w',encoding='utf-8').write(js)
        r=subprocess.run(['npx','--yes','terser@5.36.0',src,'-c','-m','--ecma','2020','-o',dst],capture_output=True,text=True,timeout=300)
        if r.returncode!=0 or not os.path.exists(dst): print("terser: no se pudo",(r.stderr or "")[-200:]); return js
        ok=subprocess.run(['node','--check',dst],capture_output=True,text=True,timeout=60)
        if ok.returncode!=0: print("terser: el resultado no pasa node --check"); return js
        out=open(dst,encoding='utf-8').read()
        if len(out)<len(js)*0.5 or len(out)>len(js): print("terser: tamaño raro, se usa el original"); return js
        print(f"terser: {len(js)//1024} KB → {len(out)//1024} KB"); return out
    except Exception as ex:
        print("terser: no se pudo",repr(ex)[:150]); return js

def _aparte(tpl):
    import hashlib as _hl
    dirapp=os.path.join(aqui,'docs','app'); os.makedirs(dirapp,exist_ok=True)
    def guarda(txt,ext):
        h=_hl.sha256(txt.encode('utf-8')).hexdigest()[:10]; nom=f'app.{h}.{ext}'; ruta=os.path.join(dirapp,nom)
        if not os.path.exists(ruta): open(ruta,'w',encoding='utf-8').write(_minifica(txt))
        return nom
    a='<script>\nconst D = __DATA__;\n'; i0=tpl.index(a); i1=tpl.index('</script>',i0)
    js=tpl[i0+len(a):i1]
    if 'const NOTES=__NOTES__;' not in js: raise ValueError('NOTES')
    js=js.replace('const NOTES=__NOTES__;','',1)
    if '__DATA__' in js or '__NOTES__' in js or '__GA_ID__' in js: raise ValueError('marcador dentro del código')
    nj=guarda(js,'js')
    tpl=tpl[:i0]+'<script>\nconst D = __DATA__;\nconst NOTES=__NOTES__;\n</script>\n<script src="/app/'+nj+'"></script>'+tpl[i1+len('</script>'):]
    # los estilos se quedan dentro (≈45 KB comprimidos): así la página se pinta en cuanto llega, sin esperar otro archivo;
    # el código se empieza a bajar desde el principio (preload) mientras el navegador lee la página
    tpl=tpl.replace('</head>','<link rel="preload" href="/app/'+nj+'" as="script">\n</head>',1)
    # versiones: las 8 más recientes de cada tipo; lo demás se borra
    lista=os.path.join(dirapp,'versiones.txt')
    try: V=[l.strip() for l in open(lista,encoding='utf-8') if l.strip()]
    except Exception: V=[]
    V=[v for v in V if v!=nj]+[nj]
    for ext in ('js',):
        de=[v for v in V if v.endswith('.'+ext)]
        for v in de[:-8]:
            V.remove(v)
            try: os.remove(os.path.join(dirapp,v))
            except Exception: pass
    open(lista,'w',encoding='utf-8').write('\n'.join(V)+'\n')
    print(f"Página ligera: código en app/{nj} ({len(js)//1024} KB)")
    return tpl
try:
    _tpl=_aparte(_tpl)
except Exception as ex:
    print("Página ligera: el código se queda dentro de la página:",repr(ex)[:150])
html=_tpl.replace('__DATA__',data).replace('__NOTES__',notas_js).replace('__GA_ID__',ga_id)
# El mapa de Explorar (≈115 KB) va en docs/datos/mapa.html y la página lo baja al abrir Explorar
try:
    _ls=html.split('\n'); _i=next(i for i,l in enumerate(_ls) if l.lstrip().startswith('<div class="mapa-wrap">'))
    with open(os.path.join(aqui,'docs','datos','mapa.html'),'w',encoding='utf-8') as _f: _f.write(_ls[_i].strip())
    _ls[_i]='  <div class="mapa-wrap" id="mapaHost"></div>'; html='\n'.join(_ls)
    print("Página ligera: mapa de Explorar aparte (datos/mapa.html)")
except StopIteration:
    print("Página ligera: no encontré el mapa en la plantilla; se queda dentro de la página")
os.makedirs(os.path.join(aqui,'docs'),exist_ok=True)
open(os.path.join(aqui,'docs','index.html'),'w',encoding='utf-8').write(html)
print(f'Listo: docs/index.html (temporada {S}, semana {wk})')
# Jugador del día de la NFL (1 dic 2026)
try: jd_nfl(int(out.get("season") or nfl.get_current_season()))
except Exception as ex: print("Jugador del día nfl: no se pudo",repr(ex)[:150])
try: nfl_semana(int(out.get("season") or nfl.get_current_season()), ps, full)
except Exception as ex: print("Equipo de la semana NFL: no se pudo", repr(ex)[:150])
# Salud para el tablero del dueño (25 nov 2026): Firestore admin/salud (solo lo lee la cuenta del dueño). Sin nombres ni correos.
try:
    _sa=os.environ.get('FIREBASE_SA','').strip()
    if _sa:
        import firebase_admin
        from firebase_admin import credentials, firestore
        if not firebase_admin._apps: firebase_admin.initialize_app(credentials.Certificate(json.loads(_sa)))
        _hoy=datetime.now(ZoneInfo('America/Mexico_City')).strftime('%Y-%m-%d')
        _st={}
        try:
            _r=_af_pide("https://v3.football.api-sports.io/status"); _rq=(_r or {}).get('requests') or {}
            _st={'hoy':_rq.get('current'),'tope':_rq.get('limit_day'),'plan':((_r or {}).get('subscription') or {}).get('plan'),'fin':((_r or {}).get('subscription') or {}).get('end')}
        except Exception as _e: _st={'error':repr(_e)[:120]}
        try:
            import cfb as _cfb; _p,_U,_mes=_cfb._uso(); _cf={'mes':_mes,'usadas':_U.get(_mes,0),'tope':_cfb.TOPE_MES}
        except Exception as _e: _cf={'error':repr(_e)[:120]}
        _ev=os.environ.get('GITHUB_EVENT_NAME','local')
        # Revisión automática (30 nov 2026): cosas que deberían estar y no están; el tablero las enseña en rojo.
        _al=[]
        for _k,_nm in (('mx','Liga MX'),('eu','Europa'),('nfl','NFL')):
            try:
                _jd=json.load(open(os.path.join('docs','datos',f'jdia_{_k}.json'),encoding='utf-8'))
                if _hoy not in (_jd.get('dia') or {}): _al.append(f'El jugador del día ({_nm}) no tiene jugador para hoy')
                if len(_jd.get('L') or [])<100: _al.append(f"El jugador del día ({_nm}) tiene pocos jugadores ({len(_jd.get('L') or [])})")
            except Exception: _al.append(f'No existe datos/jdia_{_k}.json')
        try:
            _js=json.load(open(os.path.join('docs','datos','jugadores_mx.json'),encoding='utf-8'))
            _sn=[k for k,v in (_js.get('equipos') or {}).items() if not v or not v[0] or not v[1]]
            if _sn: _al.append(f"Equipos de la Liga MX sin nombre o escudo: {', '.join(_sn)[:80]}")
        except Exception: pass
        if AF_AGOTADO[0]: _al.append('Se acabaron las consultas de API-Football en esta corrida')
        if _st.get('hoy') and _st.get('tope') and _st['hoy']>0.85*_st['tope']: _al.append(f"API-Football va en {_st['hoy']} de {_st['tope']} consultas hoy")
        if _cf.get('usadas') and _cf.get('tope') and _cf['usadas']>0.85*_cf['tope']: _al.append(f"College Football Data va en {_cf['usadas']} de {_cf['tope']} este mes")
        if _al: print("Tablero: revisión con",len(_al),"alertas")
        firestore.client().document('admin/salud').set({'build':{'t':datetime.now(ZoneInfo('UTC')).isoformat(),'por':_ev,'af_corrida':AF_USADOS[0],'af_cache':AF_DE_CACHE[0]},
            'af':_st,'cfbd':_cf,'alertas':_al,'af_dia':{_hoy:firestore.Increment(AF_USADOS[0])}},merge=True)
        print("Tablero: salud guardada")
except Exception as ex:
    print("Tablero: no se pudo guardar la salud:",repr(ex)[:150])
