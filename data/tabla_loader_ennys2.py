"""
data/tabla_loader_ennys2.py
Carga la tabla SARA 2 / ENNyS 2 (Ministerio de Salud de la Nación, 2022) y la
entrega con EXACTAMENTE el mismo esquema que data/tabla_loader.cargar_tabla(),
de modo que optimizer.py, sepa_client.py y main.py no requieren cambios
(salvo el import y la ruta del archivo en main.py).

Decisiones de diseño (todas revisables en las constantes de abajo):
  * GRUPO usa los nombres históricos de NutriPlan (Cereales, Hortalizas, Carnes,
    Aves, Embutidos, Lacteos, ...) porque SEPA y el optimizador dependen de ellos.
  * DISPONIBLE=True solo para alimentos básicos de compra cotidiana y en estado
    crudo / seco (el LP usa precio por 100 g de producto comprado; un alimento
    cocido o elaborado no se puede comparar contra ese precio).
  * VIT_A se expresa en UI como el resto del proyecto: UI = µg RAE x 3,33 (estimado).
  * YODO y SELENIO NO están en SARA 2: se mantienen las estimaciones por grupo del
    tabla_loader.py original (estimado). ZINC y FIBRA ahora son datos medidos.
"""

import re
import unicodedata
from pathlib import Path

import numpy as np
import pandas as pd

try:                                    # ejecución como paquete (api/main.py)
    from data.tabla_loader import (
        YODO_ESTIMADO_GRUPO, YODO_ESTIMADO_ALIMENTO,
        SELENIO_ESTIMADO_GRUPO, SELENIO_ESTIMADO_ALIMENTO,
        aplicar_enriquecimiento_usda, NUTRIENT_COLS,
    )
except ImportError:                     # ejecución directa dentro de data/
    from tabla_loader import (
        YODO_ESTIMADO_GRUPO, YODO_ESTIMADO_ALIMENTO,
        SELENIO_ESTIMADO_GRUPO, SELENIO_ESTIMADO_ALIMENTO,
        aplicar_enriquecimiento_usda, NUTRIENT_COLS,
    )

HOJA = "SARA2_ENNYS2"
UI_POR_UG_RAE = 3.33        # (estimado) 1 µg RAE ≈ 3,33 UI, misma equivalencia que who_requirements.py

# ─── Mapeo de columnas SARA 2 → columnas internas ─────────────────────────────
MAPA = {
    "energia_kcal": "CAL", "proteinas_g": "PR", "lipidos_g": "GR",
    "carbohidratos_disponibles_g": "HC", "agua_g": "H2O",
    "vitamina_c_mg": "VIT_C", "tiamina_b1_mg": "VIT_B1",
    "riboflavina_b2_mg": "VIT_B2", "niacina_mg": "NIAC",
    "sodio_mg": "NA", "potasio_mg": "K", "calcio_mg": "CA",
    "magnesio_mg": "MG", "hierro_mg": "FE", "cobre_mg": "CU", "fosforo_mg": "P",
    "fibra_alimentaria_g": "FIBRA", "zinc_mg": "ZINC",
    # extras que el proyecto todavía no usa pero que SARA 2 sí trae
    "vitamina_d_ug": "VIT_D_UG", "vitamina_b12_ug": "VIT_B12_UG",
    "folato_efd_ug": "FOLATO_EFD_UG", "acido_folico_ug": "ACIDO_FOLICO_UG",
    "colesterol_mg": "COLESTEROL_MG", "ag_saturados_g": "AG_SAT_G",
    "ag_trans_g": "AG_TRANS_G", "azucares_totales_g": "AZUCARES_G",
}

# ─── Grupos SARA 2 → grupos históricos de NutriPlan ───────────────────────────
GRUPO_DIRECTO = {
    "Verduras": "Hortalizas", "Frutas": "Frutas", "Huevos": "Huevos",
    "Pescados_mariscos": "Pescados", "Aceites": "Aceites",
    "Frutas_secas_semillas": "FrutosSecos",
    "Azucares_mermeladas_dulces": "Azucares",
    "Golosinas_chocolates": "Azucares",
    "Leche_postres_de_leche": "Lacteos", "Yogures": "Lacteos", "Quesos": "Lacteos",
}


def _sin_tildes(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s)
                   if unicodedata.category(c) != "Mn")


def _grupo_legumbres_cereales(n: str) -> str:
    if re.search(r"lenteja|garbanzo|poroto|arveja|soja|haba", n):
        return "Leguminosas"
    if re.search(r"^(papa|batata|choclo|mandioca)\b", n):
        return "Hortalizas"
    return "Cereales"


def _grupo_carnes(n: str) -> str:
    if re.search(r"jam[oó]n|salame|salchich|mortadela|panceta|chorizo|morcilla|"
                 r"longaniza|fiambre|pat[eé]|pastr[oó]n|cantimpalo|leberwurst|"
                 r"lomito ahumado|butifarra|cuerito", n):
        return "Embutidos"
    if re.search(r"pollo|pavo|pato\b|gallina|menudos", n):
        return "Aves"
    return "Carnes"


# ─── Disponibilidad explícita (nombre SARA 2 exacto, en minúsculas) ───────────
# Valor: (ALIMENTO, ESTADO, nombre para mostrar | None).
# ALIMENTO se elige para que coincida con las claves de ALIMENTO_A_KEYWORD
# (sepa_client.py) y así tomar el precio específico de SEPA cuando existe.
DISPONIBLES = {
    # ── Cereales, pan, pastas ────────────────────────────────────────────────
    "arroz blanco, crudo":        ("Arroz", "crudo", "Arroz blanco"),
    "arroz integral, crudo":      ("Arroz integral", "crudo", "Arroz integral"),
    "arroz yamaní, crudo":        ("Arroz yamaní", "crudo", "Arroz yamaní"),
    "avena, arrollada, cruda":    ("Avena", "arrollada, cruda", "Avena arrollada"),
    "fideos secos, crudos":       ("Fideos", "secos, crudos", "Fideos secos"),
    "fideos secos, fortificados, crudos": ("Fideos fortificados", "secos, crudos", "Fideos secos fortificados"),
    "fideos secos integrales / fideos secos de sémola y harina de legumbres, crudos":
                                  ("Fideos integrales", "secos, crudos", "Fideos integrales"),
    "fideos frescos, al huevo, crudos": ("Fideos frescos al huevo", "crudos", "Fideos frescos al huevo"),
    "pan francés o pan casero sin agregado de grasa o aceite": ("Pan francés", "", "Pan francés"),
    "pan blanco, tipo molde, lacteado": ("Pan lactal", "", "Pan lactal"),
    "pan de miga":                ("Pan de miga", "", "Pan de miga"),
    "pan árabe":                  ("Pan árabe", "", "Pan árabe"),
    "pan de salvado":             ("Pan de salvado", "", "Pan de salvado"),
    "pan criollo / semita / tortillas / bollos / harinitas": ("Pan criollo", "", "Pan criollo"),
    "pan cacho (tipo pan casero de campo, sin grasa)": ("Pan casero", "", "Pan casero"),
    # ── Legumbres ────────────────────────────────────────────────────────────
    "lentejas, crudas":           ("Lentejas", "crudas", "Lentejas"),
    "garbanzos, crudos":          ("Garbanzos", "crudos", "Garbanzos"),
    "porotos, crudos":            ("Judias blancas", "crudos", "Porotos"),
    "arveja, semilla seca entera / partida, cruda": ("Arvejas", "secas, crudas", "Arvejas secas"),
    "soja, porotos, crudos":      ("Soja", "porotos, crudos", "Soja (porotos)"),
    # ── Papa / batata / choclo (grupo Hortalizas) ────────────────────────────
    "papa, cruda":                ("Patata", "cruda", "Papa"),
    "batata, cruda":              ("Batata", "cruda", "Batata"),
    "choclo, crudo":              ("Choclo", "crudo", "Choclo"),
    # ── Carnes vacunas (promedios por tipo de corte, crudos) ─────────────────
    "vacuno, cortes magros**, promedio, crudo":
        ("Nalga", "corte magro, crudo", "Carne vacuna magra (nalga, bola de lomo, peceto)"),
    "vacuno, cortes semigrasos***, promedio, crudo":
        ("Carne picada", "corte semigraso, crudo", "Carne vacuna semigrasa (carne picada, lomo, bife angosto)"),
    "vacuno, cortes grasos*, promedio, crudo":
        ("Asado de costilla", "corte graso, crudo", "Carne vacuna grasa (asado, vacío)"),
    "cerdo, promedio, crudo":     ("Cerdo", "crudo", "Cerdo"),
    # ── Aves ─────────────────────────────────────────────────────────────────
    "pollo con piel, crudo":      ("Pollo con piel", "crudo", "Pollo con piel"),
    "pollo sin piel, crudo":      ("Pollo", "sin piel, crudo", "Pollo sin piel"),
    "pollo, pechuga sin piel, crudo": ("Pechuga de pollo", "sin piel, cruda", "Pechuga de pollo sin piel"),
    "pavo, crudo":                ("Pavo", "crudo", "Pavo"),
    # ── Embutidos ────────────────────────────────────────────────────────────
    "jamón cocido":              ("Jamón cocido", "", "Jamón cocido"),
    "salame":                     ("Salame", "", "Salame"),
    "mortadela":                  ("Mortadela", "", "Mortadela"),
    "salchicha de viena":         ("Salchicha de viena", "", "Salchicha de Viena"),
    # ── Pescados ─────────────────────────────────────────────────────────────
    "merluza, cruda":             ("Merluza", "cruda", "Merluza"),
    "abadejo, crudo":             ("Abadejo", "crudo", "Abadejo"),
    "brótola, cruda":             ("Brótola", "cruda", "Brótola"),
    "corvina, cruda":             ("Corvina", "cruda", "Corvina"),
    "salmón rosado, crudo":       ("Salmon", "rosado, crudo", "Salmón rosado"),
    "trucha, cruda":              ("Trucha", "cruda", "Trucha"),
    "pejerrey, crudo":            ("Pejerrey", "crudo", "Pejerrey"),
    "atún, enlatado al natural":  ("Atun", "enlatado al natural", "Atún al natural (lata)"),
    "atún, enlatado en aceite":   ("Atun en aceite", "enlatado en aceite", "Atún en aceite (lata)"),
    "caballa, enlatada":          ("Caballa", "enlatada", "Caballa (lata)"),
    "sardinas, enlatadas al natural": ("Sardinas", "enlatadas al natural", "Sardinas al natural (lata)"),
    "langostino":                 ("Langostino", "", "Langostino"),
    "calamar, crudo":             ("Calamar", "crudo", "Calamar"),
    "mejillón, crudo":            ("Mejillón", "crudo", "Mejillón"),
    # ── Huevos ───────────────────────────────────────────────────────────────
    "huevo de gallina, entero, crudo": ("Huevo de gallina", "entero, crudo", "Huevo"),
    # clara y yema: NO disponibles (nadie las pesa por separado); sus valores siguen en la tabla
    # ── Lácteos ──────────────────────────────────────────────────────────────
    "leche entera fluida, con vitaminas a y d": ("Leche entera fluida", "con vitaminas A y D", "Leche entera (vitaminas A y D)"),
    "leche parcialmente descremada fluida, fortificada con vitaminas a y d":
        ("Leche parcialmente descremada", "fluida, vitaminas A y D", "Leche parcialmente descremada"),
    "leche descremada en polvo, fortificada con vitaminas a y d":
        ("Leche descremada en polvo", "polvo, vitaminas A y D", "Leche descremada en polvo"),
    "leche entera en polvo, fortificada con vitaminas a y d":
        ("Leche entera en polvo", "polvo, vitaminas A y D", "Leche entera en polvo"),
    "yogur entero natural":       ("Yogur entero natural", "", "Yogur entero natural"),
    "yogur descremado":           ("Yogur descremado", "", "Yogur descremado"),
    "yogur entero saborizado":    ("Yogur entero saborizado", "", "Yogur entero saborizado"),
    "queso cremoso":              ("Queso cremoso", "", "Queso cremoso"),
    "queso cuartirolo":           ("Queso cuartirolo", "", "Queso cuartirolo"),
    "queso muzzarella":           ("Queso muzzarella", "", "Queso muzzarella"),
    "queso pategrás":             ("Queso pategrás", "", "Queso pategrás"),
    "queso holanda":              ("Queso holanda", "", "Queso holanda"),
    "queso fontina":              ("Queso fontina", "", "Queso fontina"),
    "queso sardo":                ("Queso sardo", "", "Queso sardo"),
    "queso reggianito":           ("Queso reggianito", "", "Queso reggianito"),
    "queso parmesano":            ("Queso parmesano", "", "Queso parmesano"),
    "queso provolone":            ("Queso provolone", "", "Queso provolone"),
    "queso de máquina":           ("Queso de máquina", "", "Queso de máquina"),
    "queso fresco sin sal":       ("Queso fresco", "sin sal", "Queso fresco sin sal"),
    "queso crema entero, untable": ("Queso crema", "entero, untable", "Queso crema untable"),
    "queso blanco descremado, untable": ("Queso blanco", "descremado, untable", "Queso blanco descremado"),
    "ricota":                     ("Ricota", "", "Ricota"),
    # ── Aceites ──────────────────────────────────────────────────────────────
    "aceite de girasol":          ("Aceite de girasol", "", None),
    "aceite de maíz":             ("Aceite de maíz", "", None),
    "aceite de oliva":            ("Aceite de oliva", "", None),
    "aceite de soja":             ("Aceite de soja", "", None),
    "aceite de canola":           ("Aceite de canola", "", None),
    "aceite comestible mezcla":   ("Aceite mezcla", "", "Aceite comestible mezcla"),
    # ── Azúcares y dulces ────────────────────────────────────────────────────
    # ── Chocolates y cacao (topes por porción en LIMITES_INDIVIDUALES: 'chocolate' y 'cacao') ──
    "chocolate amargo":                ("Chocolate amargo", "", None),
    "chocolate 60% cacao o más":       ("Chocolate amargo 60% cacao", "", None),
    "chocolatín / chocolate con leche": ("Chocolate con leche", "", None),
    "chocolate blanco":                ("Chocolate blanco", "", None),
    "chocolate con almendras":         ("Chocolate con almendras", "", None),
    "chocolate con maní":              ("Chocolate con maní", "", None),
    "cacao amargo*":                   ("Cacao amargo", "", None),
    "cacao en polvo sin fortificar*":  ("Cacao en polvo", "", None),
    "azúcar blanca molida":       ("Azucar", "", "Azúcar blanca"),
    "miel":                       ("Miel de Abeja", "", "Miel"),
    "dulce de leche":             ("Dulce de leche", "", None),
    "dulce de batata":            ("Dulce de batata", "", None),
    "dulce de membrillo":         ("Dulce de membrillo", "", None),
    "mermelada de frutas":        ("Mermelada", "", "Mermelada de frutas"),
    # ── Frutos secos y semillas ──────────────────────────────────────────────
    "almendra":                   ("Almendra", "", "Almendras"),
    "nuez":                       ("Nuez", "", "Nueces"),
    "avellana":                   ("Avellana", "", "Avellanas"),
    "maní tostado sin sal":       ("Mani", "tostado sin sal", "Maní tostado sin sal"),
    "semilla de chía":            ("Chía", "", "Semillas de chía"),
    "semilla de lino":            ("Lino", "", "Semillas de lino"),
    "semilla de girasol":         ("Semilla de girasol", "", None),
    "semilla de zapallo":         ("Semilla de zapallo", "", None),
}

# Alias de ALIMENTO para verduras / frutas que se aceptan por regla (crudas)
# → clave de ALIMENTO_A_KEYWORD cuando difiere del nombre natural.
ALIAS_ALIMENTO = {
    "Ají rojo / morrón rojo": "Morrón rojo",
    "Ají verde o amarillo / morrón verde o amarillo": "Morrón verde",
    "Papa": "Patata",
    "Banana": "Platano",
    "Manzana con piel": "Manzana",
    "Manzana sin piel": "Manzana sin piel",
}

# Verduras: se aceptan solo crudas, salvo estas (no se consumen como verdura)
VERDURAS_DENY = re.compile(r"hongos, secos|champignones|jardinera|medallones|prefritos|"
                           r"pickles|alcaparras|ají en conserva|palmitos|puré|desecado|"
                           r"enlatad|jengibre|brotes de soja|hakusai|chuchu|verdolaga|pencas", re.I)
# Frutas: se aceptan frescas; se descartan conservas y secas
FRUTAS_DENY = re.compile(r"enlatad|abrillantad|puré|coco rallado|orejón|pasa|desecado|"
                         r"dátiles|coctail|membrillo|kinoto|mamón|acerola|níspero|"
                         r"maracuy|sin piel", re.I)

COCCION = re.compile(r"hervid|cocid|rehogad|horno|parrilla|frit|plancha|saltead|"
                     r"vapor|microondas|grillad|estofad|braseado", re.I)

# Peso de una unidad (g) para alimentos que la gente cuenta en unidades. (estimado: huevo mediano)
PESO_UNIDAD_G = {"huevo de gallina, entero, crudo": 65.0}

LIMITE_TIPOS = None  # (los límites individuales siguen en data/tabla_loader.LIMITES_INDIVIDUALES)

# Factor de precio por forma concentrada (el LP no debe preferir leche en polvo
# solo porque tiene más nutrientes por 100 g de producto).
def _factor_precio(nombre: str) -> float:
    n = nombre.lower()
    if "en polvo" in n or "polvo" in n:
        return 4.0
    if "condensad" in n:
        return 2.5
    return 1.0


def _partir_nombre(nombre: str) -> tuple[str, str]:
    """'Acelga, cruda' -> ('Acelga', 'cruda');  'Pollo (horno)' -> ('Pollo', 'horno')."""
    m = re.match(r"^(.*?)\s*\((.*)\)\s*$", nombre)
    if m and "," not in m.group(1):
        return m.group(1).strip(), m.group(2).strip()
    if "," in nombre:
        a, e = nombre.split(",", 1)
        return a.strip(), e.strip()
    return nombre.strip(), ""


def _clasificar(nombre: str, grupo_sara: str):
    """Devuelve (grupo, disponible, alimento, estado, display)."""
    n = nombre.lower().strip()
    if grupo_sara == "Legumbres_cereales_pan_pastas":
        grupo = _grupo_legumbres_cereales(n)
    elif grupo_sara == "Carnes":
        grupo = _grupo_carnes(n)
    else:
        grupo = GRUPO_DIRECTO.get(grupo_sara, "Otros")

    if n in DISPONIBLES:
        alimento, estado, display = DISPONIBLES[n]
        return grupo, True, alimento, estado, (display or alimento)

    alimento, estado = _partir_nombre(nombre)
    display = nombre
    disponible = False

    if grupo_sara == "Verduras":
        if re.search(r"\bcrud[oa]s?\b", n) and not VERDURAS_DENY.search(n):
            disponible = True
    elif grupo_sara == "Frutas":
        if not FRUTAS_DENY.search(n) and not COCCION.search(n):
            disponible = True
        if n.startswith("manzana"):
            alimento = "Manzana"
            estado = nombre.split(" ", 1)[1] if " " in nombre else ""

    alimento = ALIAS_ALIMENTO.get(alimento, alimento)
    if estado and re.fullmatch(r"crud[oa]s?", estado.lower()) and grupo_sara in ("Verduras",):
        display = alimento_visible(alimento, nombre)
    return grupo, disponible, alimento, estado, display


def alimento_visible(alimento: str, nombre_sara: str) -> str:
    """Nombre para mostrar: sin el estado obvio (crudo/fresco)."""
    base, _ = _partir_nombre(nombre_sara)
    return base


def _estimar_oe(alimento, grupo, por_alimento, por_grupo):
    al = _sin_tildes(alimento.lower())
    for kw, val in por_alimento.items():
        if kw in al:
            return val
    return por_grupo.get(grupo, 0.0)


def cargar_tabla_ennys2(ruta_xlsx: str | Path) -> pd.DataFrame:
    """Equivalente a cargar_tabla(): mismo esquema de columnas de salida."""
    ruta = Path(ruta_xlsx)
    raw = pd.read_excel(ruta, sheet_name=HOJA, engine="openpyxl")

    filas = []
    for i, r in raw.iterrows():
        nombre = str(r["nombre"]).strip()
        grupo, disp, alimento, estado, display = _clasificar(nombre, str(r["grupo"]))
        rec = {
            "NRO": i + 1, "ALIMENTO": alimento, "ESTADO": estado,
            "GRUPO": grupo, "HOJA": "SARA2", "GRUPO_SARA2": r["grupo"],
            "NOMBRE_SARA2": nombre, "NOMBRE_COMPLETO": display,
            "DISPONIBLE": disp,
            "PESO_UNIDAD_G": PESO_UNIDAD_G.get(nombre.lower().strip(), float("nan")),
            # Disponible para buscar/analizar, pero no para que el optimizador lo elija
            "SOLO_ANALISIS": bool(disp and str(r["grupo"]) == "Golosinas_chocolates"),
        }
        for col_src, col_dst in MAPA.items():
            v = pd.to_numeric(r.get(col_src), errors="coerce")
            rec[col_dst] = v
        rec["VIT_A"] = pd.to_numeric(r.get("vitamina_a_rae_ug"), errors="coerce") * UI_POR_UG_RAE
        rec["VIT_A_RAE_UG"] = pd.to_numeric(r.get("vitamina_a_rae_ug"), errors="coerce")
        filas.append(rec)
    df = pd.DataFrame(filas)

    # Datos faltantes: macronutrientes clave ausentes → no disponible; micronutrientes → 0
    clave = ["CAL", "PR", "GR", "HC"]
    df.loc[df[clave].isna().any(axis=1), "DISPONIBLE"] = False
    micro = [c for c in df.columns if c in MAPA.values() and c not in clave] + ["VIT_A"]
    df[micro] = df[micro].fillna(0.0)

    # ── Columnas por gramo (mismo contrato que cargar_tabla) ─────────────────
    for col in NUTRIENT_COLS:
        df[f"{col}_g"] = df[col] / 100.0
    df["FIBRA_g"] = df["FIBRA"] / 100.0
    df["ZINC_g"] = df["ZINC"] / 100.0

    # ── Yodo y selenio: estimados por grupo (SARA 2 no los trae) ─────────────
    df["YODO"] = df.apply(lambda r: _estimar_oe(r["ALIMENTO"], r["GRUPO"],
                          YODO_ESTIMADO_ALIMENTO, YODO_ESTIMADO_GRUPO), axis=1)
    df["YODO_g"] = df["YODO"] / 100.0
    df["SELENIO"] = df.apply(lambda r: _estimar_oe(r["ALIMENTO"], r["GRUPO"],
                             SELENIO_ESTIMADO_ALIMENTO, SELENIO_ESTIMADO_GRUPO), axis=1)
    df["SELENIO_g"] = df["SELENIO"] / 100.0

    df["FACTOR_PRECIO"] = df["NOMBRE_SARA2"].apply(_factor_precio)
    df["PRECIO_100G"] = np.nan
    df["PRECIO_g"] = np.nan

    # Enriquecimiento USDA (selenio real donde hay coincidencia exacta de nombre).
    # El zinc medido de SARA 2 tiene prioridad sobre el del CSV.
    zinc = df["ZINC"].copy()
    df = aplicar_enriquecimiento_usda(df)
    df["ZINC"] = zinc
    df["ZINC_g"] = zinc / 100.0

    # ── Control: ALIMENTO único entre los disponibles ────────────────────────
    d = df[df["DISPONIBLE"]]
    dup = d[d.duplicated("ALIMENTO", keep=False)]
    if len(dup):
        print("⚠ ALIMENTO repetido entre disponibles (el analizador toma el primero):")
        print(dup[["ALIMENTO", "NOMBRE_SARA2"]].to_string(index=False))

    n_disp = int(df["DISPONIBLE"].sum())
    print(f"✓ Tabla SARA 2 cargada: {len(df)} alimentos, {n_disp} disponibles para optimización")
    return df


# Alias con el nombre que usa main.py
cargar_tabla = cargar_tabla_ennys2


if __name__ == "__main__":
    import sys
    t = cargar_tabla_ennys2(sys.argv[1] if len(sys.argv) > 1 else "ennys2_tabla.xlsx")
    print(t[t["DISPONIBLE"]].groupby("GRUPO").size())
