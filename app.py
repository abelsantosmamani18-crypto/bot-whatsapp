import os
import re
import sys
import time
import queue
import base64
import secrets
import threading
import traceback
import unicodedata
import requests
from datetime import datetime, timedelta, timezone
from functools import wraps
from flask import Flask, request, jsonify, render_template, session, Response

app = Flask(__name__)

# --- VARIABLES DE ENTORNO (BASE ORIGINAL + ACCESO AL PANEL + SUPABASE) ---
VERIFY_TOKEN = os.environ.get("VERIFY_TOKEN", "bot_melamina_cejas_2026")
WHATSAPP_TOKEN = os.environ.get("WHATSAPP_TOKEN")
PHONE_NUMBER_ID = os.environ.get("PHONE_NUMBER_ID")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
PANEL_PASSWORD = os.environ.get("PANEL_PASSWORD", "").strip()

SUPABASE_URL = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "").strip()
CUENTA_ID = os.environ.get("CUENTA_ID", "creas_y_aprendes").strip() or "creas_y_aprendes"
SUPABASE_KEEPALIVE_SEGUNDOS = 12 * 3600  # Pulso cada 12h para evitar pausa por inactividad

app.secret_key = os.environ.get("FLASK_SECRET_KEY") or f"{PANEL_PASSWORD}_creas_y_aprendes_secret_2026"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

TZ_PERU = timezone(timedelta(hours=-5))
MIME_SOPORTADOS_GEMINI = {
    "image/jpeg", "image/png", "image/webp", "image/gif", "application/pdf",
    "audio/ogg", "audio/mpeg", "audio/mp3", "audio/mp4", "audio/aac",
    "audio/wav", "audio/webm", "audio/flac", "audio/m4a", "audio/x-m4a",
}
MIME_AUDIO_ALIAS = {"audio/m4a": "audio/mp4", "audio/x-m4a": "audio/mp4"}
MAX_BYTES_GEMINI = 5 * 1024 * 1024  # 5 MB máximo para proteger RAM en Render

# --- ARCHIVO ÚNICO DE PROMPT CON SEPARADORES INTERNOS (6 ANEXOS MODULARES) ---
ARCHIVO_PROMPT = "prompt_ventas_universal.txt"
PATRON_SEPARADORES = re.compile(
    r"^\s*===\s*(ANEXO_EMBUDO_FRIO|ANEXO_TEMARIO|ANEXO_PAGOS_BASE|ANEXO_YAPE_PLIN|ANEXO_PAGOEFECTIVO|ANEXO_PAGOS|ANEXO_POSTPAGO)\s*===\s*$",
    flags=re.MULTILINE | re.IGNORECASE,
)
MAPA_SEPARADORES = {
    "ANEXO_EMBUDO_FRIO": "embudo_frio",
    "ANEXO_TEMARIO": "temario",
    "ANEXO_PAGOS_BASE": "pagos_base",
    "ANEXO_YAPE_PLIN": "yape_plin",
    "ANEXO_PAGOEFECTIVO": "pagoefectivo",
    "ANEXO_PAGOS": "pagos_base",  # Respaldo de compatibilidad si existiera etiqueta anterior
    "ANEXO_POSTPAGO": "postpago",
}

# --- FILTROS ANTI-FUGA DE DIRECTIVAS INTERNAS ---
PATRON_FUGA_CORCHETES = re.compile(
    r"\[(?:INSTRUCCI[ÓO]N\s+INTERNA|ORDEN\s+INTERNA|INSTRUCCI[ÓO]N\s+DE\s+(?:VISI[ÓO]N|AUDIO)|ANEXO\b)[^\n\]]*\]?",
    flags=re.IGNORECASE,
)
PATRON_FUGA_LINEA = re.compile(
    r"^\s*(?:GU[ÍI]A\s+INTERNA\s+DE\s+(?:CIERRE|SEGUIMIENTO|VISI[ÓO]N|AUDIO|ETAPA|POST-LINK)[^\n]*|===\s*ANEXO_[A-Z_]+\s*===)\s*$",
    flags=re.IGNORECASE | re.MULTILINE,
)
PATRON_ETIQUETA_PREFIJO = re.compile(
    r"^\s*(?:P[áa]rrafo\s+aparte|Bloque\s+\d+|Caso\s+[A-E]|Opci[óo]n\s+\d+)\s*:\s*",
    flags=re.IGNORECASE | re.MULTILINE,
)

# --- URLs MULTIMEDIA Y TEXTOS FIJOS DEL EMBUDO (PASOS 1 AL 3 + LANDING GRATIS) ---
URL_VIDEO_GANCHO = "https://cdn.jsdelivr.net/gh/abelsantosmamani18-crypto/bot-whatsapp@main/static/velas_y_jabones/video-gancho.mp4"
URL_TEMARIO = "https://cdn.jsdelivr.net/gh/abelsantosmamani18-crypto/bot-whatsapp@main/static/velas_y_jabones/temario.pdf"
URL_CERTIFICADO = "https://cdn.jsdelivr.net/gh/abelsantosmamani18-crypto/bot-whatsapp@main/static/velas_y_jabones/certificado.png"
URL_PLATAFORMA = "https://cdn.jsdelivr.net/gh/abelsantosmamani18-crypto/bot-whatsapp@main/static/velas_y_jabones/video-plataforma.mp4"
URL_BONOS = "https://cdn.jsdelivr.net/gh/abelsantosmamani18-crypto/bot-whatsapp@main/static/velas_y_jabones/bonos.pdf"

CATALOGO_ARCHIVOS_RESPALDO = {
    "temario.pdf": f"[DOCUMENT:{URL_TEMARIO}]",
    "certificado.png": f"[IMAGE:{URL_CERTIFICADO}]",
    "video-plataforma.mp4": f"[VIDEO:{URL_PLATAFORMA}]",
    "bonos.pdf": f"[DOCUMENT:{URL_BONOS}]",
}

TEXTO_LANDING_INICIO = (
    "¡Hola! Soy *Carla*, de *Creas y Aprendes* 👋. "
    "Qué bueno que ya revisaste el programa *3x1* ✨.\n\n"
    "Cuéntame, ¿cuál es esa duda que tienes para ayudarte ahora mismo? 😊"
)

TEXTO_PASO_1 = (
    f"[VIDEO:{URL_VIDEO_GANCHO}]\n"
    "¡Hola! Soy *Carla*, te doy la bienvenida a *Creas y Aprendes* 👋. "
    "En el video de arriba, nuestra instructora *Laura Salamanca* te muestra todo lo que lograrás crear con nuestro *programa 3x1* ✨.\n\n"
    "Cuéntame, ¿te gustaría aprender desde cero para *crear tu propia marca* de velas y jabones y tener un *negocio rentable* desde casa? 😊"
)

TEXTO_PASO_2 = (
    "¡Qué alegría leer eso! Aquí no vas a adivinar ni desperdiciar materiales: aprenderás *paso a paso desde cero*, "
    "con las medidas y temperaturas exactas para lograr acabados profesionales y vender bajo tu propia marca ✨.\n\n"
    f"[DOCUMENT:{URL_TEMARIO}]\n"
    "👆📄 Para que veas exactamente todo lo que vas a dominar, arriba tienes el *temario oficial en PDF* con los módulos de los 3 programas (*Velas, Jabones y creación de tu Marca*) 📋.\n\n"
    f"[IMAGE:{URL_CERTIFICADO}]\n"
    "🎓 Y para respaldar tu emprendimiento frente a tus clientes, al finalizar recibirás este *Certificado Internacional* con tu nombre 💫.\n\n"
    "¿Tienes alguna consulta sobre los módulos o te muestro ahora los *18 bonos*, la *plataforma por dentro* y el *precio promocional*? 🎁"
)

TEXTO_PASO_3 = (
    f"[DOCUMENT:{URL_BONOS}]\n"
    "👆📄 Para que tu marca destaque desde el primer día, desbloqueas gratis en tu plataforma *18 bonos exclusivos* "
    "(cursos extra en video HD, recetarios, lista de proveedores y plantillas en Excel). Arriba tienes el catálogo completo 🎁.\n\n"
    f"[VIDEO:{URL_PLATAFORMA}]\n"
    "🎥 Y para que veas lo práctico que es aprender a tu ritmo desde casa, arriba te muestro nuestra *plataforma por dentro* en *video HD* ✨.\n\n"
    "El valor normal de los *3 programas completos* es ~$60 USD~, pero con el *50% de descuento* accedes de por vida al *3x1* "
    "por un *único pago de $30 USD* —una inversión que podrías recuperar vendiendo tus primeros *4 sets* 🔥.\n\n"
    "Y para tu total seguridad, pagas directo en *Hotmart* con *tarjeta de débito*, *tarjeta de crédito*, *PayPal* o *medios de pago locales*, "
    "con *7 días de garantía*: revisas las clases por dentro y, si no cumple tus expectativas, te devuelven el *100%* 🛡️.\n\n"
    "¿Te envío tu *enlace oficial* para que veas tu monto exacto y los medios de pago disponibles, o tienes alguna duda? 📲"
)

# --- ROTACIÓN INTERCALADA Y NEUTRA PARA CASO D (verbo, palanca, emoji, claves_a_evitar) ---
ROTACION_CASO_D = (
    (
        "¿Te queda alguna otra duda o te envío...",
        "tu *enlace oficial* con el *50% de descuento* para que veas tu monto exacto y los medios de pago disponibles",
        "✨",
        ("monto exacto", "enlace oficial con el", "medios de pago", "medio de pago", "aceptan"),
    ),
    (
        "¿Aprovechamos...",
        "el precio promocional de *$30 USD* (único pago de por vida) en lugar de ~$60 USD~",
        "🔥",
        ("$30", "30 usd", "$60", "precio", "cuesta"),
    ),
    (
        "¿Todo claro por aquí para preparar...",
        "tu ingreso y empezar con acompañamiento desde casa en la *Comunidad VIP*",
        "📲",
        ("comunidad vip", "acompanamiento", "profesora", "soporte"),
    ),
    (
        "¿Desbloqueamos...",
        "gratis tus *18 bonos exclusivos* junto con tu acceso de por vida",
        "🎁",
        ("18 bonos", "bonos exclusivos", "bonos"),
    ),
    (
        "¿Quieres aclarar algún otro detalle o avanzamos...",
        "con el respaldo de los *7 días de garantía* en Hotmart",
        "🛡️",
        ("garantia", "7 dias", "devolucion", "reembolso"),
    ),
    (
        "¿Empezamos...",
        "con los *3 programas completos* del *3x1*",
        "🎓",
        ("3 programas", "3x1", "otro curso", "velas artesanales", "jabones artesanales"),
    ),
)

# --- SEÑALES INEQUÍVOCAS DE ENTRADA DESDE LANDING WEB (NO SE CRUZA CON FAN PAGE DE FACEBOOK) ---
SENALES_LANDING = (
    "revise la pagina del programa",
    "pagina del programa 3x1",
    "pagina del programa",
    "duda antes de inscribirme",
    "tengo una duda antes de inscribirme",
    "pagina web",
    "revise la web",
    "vi la web",
    "vengo de la web",
)

# --- REGLAS DE FILTRO CONSERVADOR (PASOS GRATIS) Y DISPARADORES DE ANEXOS ---
BLOQUEO_PASO_1_FRASES = (
    "precio", "cuanto", "cuesta", "costo", "valor", "presencial", "donde",
    "ubicacion", "direccion", "horario", "yape", "plin", "pago", "pagar",
    "tarjeta", "efectivo", "paypal", "pay pal", "cuota", "material", "insumo", "certificado",
    "diploma", "link", "enlace", "garantia", "tiempo", "duracion", "gratis",
    "bono", "temario", "modulo", "hotmart", "pague", "compre", "estafa", "confiable",
    "seguro", "como funciona", "como es", "como llega", "que incluye", "incluye",
    "de que trata", "que es", "voucher", "comprobante", "correo", "error", "ayuda",
    "oxxo", "nequi", "neki", "efecty", "baloto", "spei", "mercado pago", "mercadopago",
    "bancolombia", "sencillito", "servipag", "debito bancario", "pago sepa", "con sepa",
    "aceptan sepa", "daviplata", "bizum", "zelle",
    "dolar", "dolares", "moneda", "pesos", "soles", "cambio",
)

BLOQUEO_PASO_1_PALABRAS = {"vale", "hora", "horas", "dura", "duran", "usd", "pse", "mach", "peso", "oxo"}

BLOQUEO_EXTRA_SOLO_FRIO = ("duda", "dudas", "web", "inscribirme", "inscripcion", "revise")

SALUDOS_PASO_1 = (
    "hola", "buenas", "buen dia", "buenos dias", "info", "informacion", "interesa",
    "quisiera", "quiero", "curso", "taller", "programa", "detalles", "saludos",
    "hey", "hi", "velas", "jabones", "3x1",
)

PALABRAS_AFIRMATIVAS = {
    "si", "sii", "siii", "siiii", "claro", "dale", "ok", "okay", "vale", "bueno",
    "genial", "perfecto", "encantaria", "gustaria", "quisiera", "quiero", "enviame",
    "enviamelo", "pasame", "pasamelo", "mandame", "mandamelo", "muestrame", "porfa",
    "favor", "obvio", "seguro", "listo", "va", "sip", "excelente", "super", "envialo",
    "pasalo", "mandalo",
}

PALABRAS_BLOQUEO_CONFIRMACION = {
    "no", "pero", "aunque", "cuanto", "cuesta", "vale", "presencial", "donde",
    "como", "cuando", "quien", "porque", "duda", "dudas", "consulta", "consultas",
    "pregunta", "preguntas", "yape", "plin", "tarjeta", "pago", "pagar", "caro",
    "dinero", "plata", "pensar", "luego", "despues", "material", "materiales",
    "horario", "horarios", "tiempo", "garantia", "link", "enlace", "gratis", "ya",
    "pague", "compre", "correo", "hotmart", "solo", "solamente", "unicamente",
    "jabon", "jabones", "vela", "velas", "requiero", "momento", "necesito", "busco",
    "gracias", "agradezco", "entendido", "reviso", "revisare", "aviso", "avisare",
    "error", "ayuda", "voucher", "oxxo", "oxo", "nequi", "neki", "pse", "efecty",
    "paypal", "bancolombia", "servipag", "sencillito", "mach", "spei", "daviplata",
    "bizum", "zelle", "experiencia", "virtual", "online",
}

DISPARADORES_TEMARIO = (
    "temario", "modulo", "bono", "receta", "vela", "jabon", "cera", "glicerina",
    "molde", "yeso", "alabastro", "sosa", "saponif", "shampoo", "champu", "bomba",
    "balsamo", "difusor", "desmaquill", "navid", "grinch", "adviento", "halloween",
    "carbon", "avena", "cafe", "lufa", "arroz", "chocolate", "manzanilla", "curcuma",
    "lavanda", "romero", "calendula", "aloe", "jelly", "afrodis", "mascota", "bebe",
    "infantil", "canva", "capcut", "excel", "finanza", "negocio", "marca", "redes",
    "reel", "google maps", "material", "insumo", "provee", "capital", "inversion",
    "recuper", "ganan", "rentab", "maquina", "microonda", "gramera", "alcohol",
    "fragancia", "aroma", "pabilo", "colorante", "contenido", "aprender", "incluye",
    "ensen", "clase", "leccion", "laura", "andres", "instructor", "profesor", "manitas",
)

DISPARADORES_PAGOS_BASE = (
    "tarjet", "debit", "credit", "cuota", "paypal", "pay pal", "efectivo", "banco",
    "medio", "metodo", "cupon", "109", "189", "aromaterapia", "arcilla", "polimeric",
    "casilla", "marcar", "captura", "pantallazo", "boton", "error", "rechaz", "fallo",
    "falla", "no puedo", "no me deja", "trabo", "trabado", "limite", "saldo", "checkout",
    "formulario", "deposito", "transfer", "oxxo", "nequi", "neki", "efecty", "baloto",
    "spei", "mercado pago", "mercadopago", "bancolombia", "sencillito", "servipag",
    "debito bancario", "pago sepa", "con sepa", "aceptan sepa", "sepa debito",
    "daviplata", "bizum", "zelle", "billetera", "dolar", "dolares", "moneda",
    "pesos", "soles", "cambio", "pagos", "acepta", "como pago", "como se paga",
    "donde pago", "pagar por", "puedo pagar",
)

DISPARADORES_PAGOS_BASE_PALABRAS = {"dni", "pse", "usd", "mach", "peso", "oxo"}

DISPARADORES_YAPE_PLIN = (
    "yap", "plin", "aprob", "codigo de aprob", "confirmar pago",
    "solicitar aprob", "compras por internet", "dlocal",
)

DISPARADORES_PAGOEFECTIVO = (
    "pagoefectivo", "pago efectivo", "plin", "interbank", "bbva", "bcp",
    "scotiabank", "banbif", "caja arequipa", "tambo", "kasnet", "agente",
    "western union", "banca por internet", "pago de servicios", "voucher",
    "baucher", "pedido recibido",
)

DISPARADORES_PAGOEFECTIVO_PALABRAS = {"cip"}

DISPARADORES_POSTPAGO = (
    "pague", "pagado", "ya hice", "ya cancel", "ya yape", "ya deposit", "ya transfer",
    "ya compr", "ya me inscrib", "voucher", "baucher", "comprobante", "recibo",
    "constancia", "pedido recibido", "correo", "email", "mail", "gmail",
    "spam", "bandeja", "no me llega", "no llega", "hotmart", "aplicacion",
    "play store", "app store", "acceder", "acceso", "entrar", "ingresar", "ingreso",
    "mis compras", "contrasena", "clave", "6 digitos", "digitos",
    "codigo de 6", "codigo de seguridad", "codigo de verificacion", "codigo al correo",
    "verificar", "verificacion", "grupo", "vip", "comunidad", "descripcion",
    "equivoque", "mal escrito", "cambiar correo", "cambio de correo",
)

DISPARADORES_POSTPAGO_PALABRAS = {"cip", "app", "hp"}

# --- CONFIGURACIÓN DE REMARKETING INTELIGENTE (2 HORAS PAREJAS: SOLO POST-PRECIO Y POST-LINK) ---
REMARKETING_MINUTOS = float(os.environ.get("REMARKETING_MINUTOS", "120"))
REMARKETING_HORA_INICIO = (8, 30)   # 8:30 a.m. hora Lima
REMARKETING_HORA_FIN = (22, 0)      # 10:00 p.m. hora Lima
VENTANA_META_SEGUNDOS = 23.5 * 3600 # Margen seguro dentro de las 24h gratis de Meta

# --- MEMORIA RAM Y BUZÓN TEMPORAL (BASE ORIGINAL + RESPALDO INSTANTÁNEO) ---
historial_conversaciones = {}
buzon_mensajes = {}
buzon_media = {}
timers = {}
candados_clientes = {}
mensajes_procesados = set()
ESPERA_SEGUNDOS = 5.0

# --- MEMORIA DE REMARKETING (SINCRONIZADA CON SUPABASE) ---
timers_remarketing = {}
estado_remarketing = {}

# --- MEMORIA DEL PANEL EN VIVO (CACHÉ RAM + PERSISTENCIA EN SUPABASE) ---
clientes_panel = {}
mensajes_panel = {}

# --- EL CANDADO DE SEGURIDAD (RLock reentrante para evitar bloqueos) ---
semaforo = threading.RLock()

# --- COLA DE ESCRITURA PERSISTENTE PARA SUPABASE (COMPATIBLE CON GUNICORN --preload) ---
cola_supabase = None
_worker_supabase_pid = None
_worker_supabase_hilo = None
ultimo_ping_supabase = 0.0
_supabase_inicializado = False


def ahora_peru():
    return datetime.now(TZ_PERU).strftime("%d/%m/%Y %H:%M")


def log(mensaje):
    """Imprime directo a stderr con flush inmediato para visibilidad real en Render."""
    print(f"[{datetime.now(TZ_PERU).strftime('%H:%M:%S')}] {mensaje}", file=sys.stderr, flush=True)


# --- PERSISTENCIA EN SUPABASE (POSTGRESQL VÍA REST API SIN LIBRERÍAS NUEVAS) ---
def supabase_activo():
    return bool(SUPABASE_URL and SUPABASE_KEY)


def _supabase_headers(extra=None):
    headers = {
        "apikey": SUPABASE_KEY,
        "Content-Type": "application/json",
    }
    # Claves legacy (JWT eyJ...) usan también Authorization: Bearer; claves nuevas sb_secret_ usan solo apikey.
    if SUPABASE_KEY.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {SUPABASE_KEY}"
    if extra:
        headers.update(extra)
    return headers


def _supabase_request(metodo, tabla, params=None, json_body=None, extra_headers=None, timeout=(5, 10)):
    if not supabase_activo():
        return None
    url = f"{SUPABASE_URL}/rest/v1/{tabla}"
    headers = _supabase_headers(extra_headers)
    for intento in range(2):
        try:
            res = requests.request(
                metodo,
                url,
                headers=headers,
                params=params,
                json=json_body,
                timeout=timeout,
            )
            if res.status_code < 400:
                return res
            log(f"[SUPABASE ERROR] {metodo} {tabla} HTTP {res.status_code}: {res.text[:250]}")
            if res.status_code in (429, 500, 502, 503, 504) and intento == 0:
                time.sleep(1.5)
                continue
            return res
        except requests.exceptions.RequestException as e:
            log(f"[SUPABASE EXCEPCION] {metodo} {tabla} intento {intento + 1}: {e}")
            if intento == 0:
                time.sleep(1.5)
                continue
    return None


def _construir_fila_cliente_locked(telefono):
    """Snapshot del cliente listo para Supabase. Debe llamarse con `semaforo` adquirido."""
    cli = clientes_panel.get(telefono)
    if not cli:
        return None
    return {
        "cuenta_id": CUENTA_ID,
        "telefono": telefono,
        "nombre": cli.get("nombre") or telefono,
        "estado_bot": cli.get("estado_bot") or "ACTIVO",
        "etapa": cli.get("etapa") or "Nuevo",
        "ultimo_mensaje": cli.get("ultimo_mensaje") or "",
        "ultima_fecha": cli.get("ultima_fecha") or "",
        "notas": cli.get("notas") or "",
        "no_leidos": int(cli.get("no_leidos") or 0),
        "orden_ts": float(cli.get("_orden") or time.time()),
        "historial_ia": list(historial_conversaciones.get(telefono, []))[-20:],
        "estado_rmk": dict(estado_remarketing.get(telefono, {})),
        "actualizado_en": datetime.now(timezone.utc).isoformat(),
    }


def _asegurar_worker_supabase_locked():
    """Debe llamarse con `semaforo` adquirido. Arranca el hilo escritor en el PID real del worker."""
    global cola_supabase, _worker_supabase_pid, _worker_supabase_hilo
    pid_actual = os.getpid()
    if (
        _worker_supabase_pid == pid_actual
        and cola_supabase is not None
        and _worker_supabase_hilo is not None
        and _worker_supabase_hilo.is_alive()
    ):
        return cola_supabase

    q = queue.Queue(maxsize=2000)
    cola_supabase = q
    _worker_supabase_pid = pid_actual
    _worker_supabase_hilo = threading.Thread(target=_worker_supabase, args=(q,), daemon=True)
    _worker_supabase_hilo.start()
    log(f"[SUPABASE WORKER] Hilo escritor activo en PID {pid_actual}")
    return q


def encolar_tarea_supabase(tipo, payload, esperar=False):
    if not supabase_activo():
        return
    with semaforo:
        q = _asegurar_worker_supabase_locked()
    evento = threading.Event() if esperar else None
    try:
        q.put_nowait((tipo, payload, evento))
    except queue.Full:
        log(f"[SUPABASE AVISO] Cola llena, omitiendo tarea {tipo}.")
        return
    if evento:
        evento.wait(timeout=5.0)


def programar_guardado_cliente(telefono):
    if not supabase_activo():
        return
    with semaforo:
        fila = _construir_fila_cliente_locked(telefono)
    if fila:
        encolar_tarea_supabase("upsert_cliente", fila)


def _worker_supabase(q):
    global ultimo_ping_supabase
    while True:
        tipo, payload, evento = q.get()
        try:
            if tipo == "upsert_cliente":
                res = _supabase_request(
                    "POST",
                    "clientes",
                    params={"on_conflict": "cuenta_id,telefono"},
                    json_body=payload,
                    extra_headers={"Prefer": "resolution=merge-duplicates,return=minimal"},
                )
                if res is not None and res.status_code < 400:
                    ultimo_ping_supabase = time.time()

            elif tipo == "insert_mensaje":
                res = _supabase_request(
                    "POST",
                    "mensajes",
                    json_body=payload,
                    extra_headers={"Prefer": "return=minimal"},
                )
                if res is not None and res.status_code < 400:
                    ultimo_ping_supabase = time.time()

            elif tipo == "delete_cliente":
                tel = payload.get("telefono", "")
                if tel:
                    res = _supabase_request(
                        "DELETE",
                        "clientes",
                        params={"cuenta_id": f"eq.{CUENTA_ID}", "telefono": f"eq.{tel}"},
                        extra_headers={"Prefer": "return=minimal"},
                    )
                    if res is not None and res.status_code < 400:
                        ultimo_ping_supabase = time.time()

            elif tipo == "keepalive":
                res = _supabase_request(
                    "GET",
                    "clientes",
                    params={"cuenta_id": f"eq.{CUENTA_ID}", "select": "telefono", "limit": "1"},
                    timeout=(5, 10),
                )
                if res is not None and res.status_code < 400:
                    ultimo_ping_supabase = time.time()
                    log("[SUPABASE KEEPALIVE] Pulso automático OK (base activa).")
        except Exception:
            log(f"[SUPABASE WORKER ERROR] {traceback.format_exc()}")
        finally:
            if evento:
                evento.set()
            q.task_done()


def cargar_desde_supabase():
    """Hidrata clientes, mensajes, memoria de Carla y remarketing desde Supabase al arrancar."""
    global ultimo_ping_supabase
    if not supabase_activo():
        log("[SUPABASE] Sin credenciales configuradas; operando solo en RAM.")
        return

    res_cli = _supabase_request(
        "GET",
        "clientes",
        params={
            "cuenta_id": f"eq.{CUENTA_ID}",
            "order": "orden_ts.desc",
            "limit": "500",
        },
        timeout=(5, 12),
    )
    if res_cli is None or res_cli.status_code >= 400:
        log("[SUPABASE AVISO] No se pudo cargar tabla clientes al iniciar; continuando con respaldo en RAM.")
        return

    filas_clientes = res_cli.json() or []

    res_msg = _supabase_request(
        "GET",
        "mensajes",
        params={
            "cuenta_id": f"eq.{CUENTA_ID}",
            "order": "id.desc",
            "limit": "3000",
        },
        timeout=(5, 12),
    )
    filas_mensajes = (res_msg.json() or []) if (res_msg is not None and res_msg.status_code < 400) else []

    with semaforo:
        for fila in filas_clientes:
            tel = str(fila.get("telefono") or "").strip()
            if not tel:
                continue
            clientes_panel[tel] = {
                "telefono": tel,
                "nombre": fila.get("nombre") or tel,
                "estado_bot": fila.get("estado_bot") or "ACTIVO",
                "etapa": fila.get("etapa") or "Nuevo",
                "ultimo_mensaje": fila.get("ultimo_mensaje") or "",
                "ultima_fecha": fila.get("ultima_fecha") or "",
                "notas": fila.get("notas") or "",
                "no_leidos": int(fila.get("no_leidos") or 0),
                "_orden": float(fila.get("orden_ts") or 0),
            }

            hist = fila.get("historial_ia")
            if isinstance(hist, list) and hist:
                historial_conversaciones[tel] = [str(x) for x in hist[-20:]]

            rmk = fila.get("estado_rmk")
            if isinstance(rmk, dict) and rmk:
                base_rmk = {
                    "origen_landing": False,
                    "precio_enviado": False,
                    "link_enviado": False,
                    "pago_confirmado": False,
                    "enviado_post_precio": False,
                    "enviado_post_link": False,
                    "ultima_interaccion_cliente": float(fila.get("orden_ts") or time.time()),
                }
                base_rmk.update(rmk)
                estado_remarketing[tel] = base_rmk

        # Los mensajes vienen del más reciente al más antiguo; se invierten para orden cronológico
        for m in reversed(filas_mensajes):
            tel = str(m.get("telefono") or "").strip()
            if not tel:
                continue
            mensajes_panel.setdefault(tel, []).append({
                "remitente": (m.get("remitente") or "CLIENTE").upper(),
                "texto": m.get("texto") or "",
                "fecha": m.get("fecha") or "",
                "media_id": m.get("media_id") or "",
                "media_type": m.get("media_type") or "text",
            })

        for tel in list(mensajes_panel.keys()):
            if len(mensajes_panel[tel]) > 150:
                mensajes_panel[tel] = mensajes_panel[tel][-150:]

    ultimo_ping_supabase = time.time()
    log(f"[SUPABASE] Conectado y cargado: {len(filas_clientes)} clientes y {len(filas_mensajes)} mensajes ({CUENTA_ID}).")


def verificar_keepalive_supabase():
    """Aprovecha el ping que mantiene despierto a Render para dar un pulso a Supabase cada 12h."""
    global ultimo_ping_supabase
    if not supabase_activo():
        return
    ahora = time.time()
    with semaforo:
        if (ahora - ultimo_ping_supabase) < SUPABASE_KEEPALIVE_SEGUNDOS:
            return
        ultimo_ping_supabase = ahora
    encolar_tarea_supabase("keepalive", {})


def inicializar_supabase():
    global _supabase_inicializado
    with semaforo:
        if _supabase_inicializado:
            return
        _supabase_inicializado = True
    if supabase_activo():
        cargar_desde_supabase()
    else:
        log("[SUPABASE] Sin credenciales configuradas; operando solo en RAM.")


def normalizar_texto(texto):
    """Convierte a minúsculas y quita tildes para comparaciones tolerantes a errores."""
    if not texto:
        return ""
    nfkd = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in nfkd if not unicodedata.combining(c)).strip()


def es_mensaje_landing(texto_norm):
    """Detecta si el cliente llegó desde el botón de WhatsApp de la landing web."""
    if not texto_norm:
        return False
    return any(s in texto_norm for s in SENALES_LANDING)


def es_cortesia_o_aviso_postlink(texto_raw):
    """Detecta respuestas cortas de cortesía o aviso de pago en curso tras el enlace (sin negativas, dudas ni errores)."""
    texto_limpio = (texto_raw or "").strip()
    if not texto_limpio or "?" in texto_limpio or "¿" in texto_limpio:
        return False
    texto_norm = normalizar_texto(texto_limpio)
    palabras = re.findall(r"[a-z0-9]+", texto_norm)
    if not palabras or len(palabras) > 8:
        return False

    negativas_o_aplazamiento = (
        "no gracias", "no, gracias", "por ahora no", "lo voy a pensar",
        "lo pensare", "luego", "despues", "mas adelante", "otro dia",
        "todavia no", "aun no", "no puedo", "no me deja", "no abre",
    )
    if any(n in texto_norm for n in negativas_o_aplazamiento):
        return False

    palabras_duda_o_traba = (
        "error", "trabo", "trabado", "necesito ayuda", "me ayudas", "ayudame",
        "me puedes ayudar", "ayuda con", "ayuda por favor", "duda", "consulta",
        "como", "donde", "cuanto", "dolar", "soles", "pesos", "tarjeta", "yape",
        "plin", "efecty", "nequi", "oxxo", "paypal", "pagoefectivo", "correo",
        "pague", "pagado", "comprobante", "voucher",
    )
    if any(k in texto_norm for k in palabras_duda_o_traba):
        return False

    frases_cortesia_aviso = (
        "gracias", "muchas gracias", "mil gracias", "ok", "okay", "okey", "dale",
        "listo", "perfecto", "genial", "entendido", "excelente", "chevere",
        "ahorita lo hago", "ahorita lo voy a hacer", "ahorita pago", "ahora lo hago",
        "ahora pago", "ya voy a pagar", "voy a pagar", "voy a ingresar",
        "voy a entrar", "ya entro", "ya ingreso", "ya lo hago", "enseguida pago",
        "en un momento", "un momento", "voy a revisar", "lo reviso",
    )
    return any(f in texto_norm for f in frases_cortesia_aviso)


def leer_archivo_texto(ruta, fallback=""):
    try:
        with open(ruta, "r", encoding="utf-8") as archivo:
            return archivo.read().strip()
    except Exception:
        return fallback


def cargar_prompt_modular():
    """
    Lee `prompt_ventas_universal.txt` y lo separa en memoria en:
    nucleo + embudo_frio + temario + pagos_base + yape_plin + pagoefectivo + postpago.
    """
    secciones = {
        "nucleo": "",
        "embudo_frio": "",
        "temario": "",
        "pagos_base": "",
        "yape_plin": "",
        "pagoefectivo": "",
        "postpago": "",
    }
    contenido = leer_archivo_texto(ARCHIVO_PROMPT)
    if not contenido:
        log(f"[PROMPT ERROR] {ARCHIVO_PROMPT} no encontrado o vacío.")
        secciones["nucleo"] = "Eres Carla, asesora de ventas de Creas y Aprendes."
        return secciones

    partes = PATRON_SEPARADORES.split(contenido)
    secciones["nucleo"] = partes[0].strip()

    for idx in range(1, len(partes), 2):
        clave_sep = partes[idx].strip().upper()
        bloque = partes[idx + 1].strip() if (idx + 1) < len(partes) else ""
        nombre_seccion = MAPA_SEPARADORES.get(clave_sep)
        if nombre_seccion:
            secciones[nombre_seccion] = bloque

    if len(partes) == 1:
        log(f"[PROMPT AVISO] No se detectaron separadores ===ANEXO_...=== en {ARCHIVO_PROMPT}; usando archivo completo.")
    else:
        faltantes = [
            k for k in ("embudo_frio", "temario", "pagos_base", "yape_plin", "pagoefectivo", "postpago")
            if not secciones[k]
        ]
        if faltantes:
            log(f"[PROMPT AVISO] Secciones vacías o sin separador en {ARCHIVO_PROMPT}: {faltantes}")

    if not secciones["nucleo"]:
        secciones["nucleo"] = contenido

    return secciones


def limpiar_etiquetas_para_panel(texto):
    if not texto:
        return ""
    def _reemplazar(match):
        tipo = match.group(1).upper()
        archivo = match.group(2).strip().split("/")[-1]
        return f"[{tipo}: {archivo}]"
    return re.sub(r'\[(VIDEO|IMAGE|DOCUMENT|AUDIO):([^\]]+)\]', _reemplazar, texto, flags=re.IGNORECASE).strip()


def compactar_para_historial(texto):
    """Reemplaza URLs largas de multimedia por notas simples sin corchetes para ahorrar tokens sin que la IA las imite."""
    if not texto:
        return ""
    def _reemplazar(match):
        archivo = match.group(2).strip().split("/")[-1]
        return f"(archivo ya enviado antes: {archivo})"
    return re.sub(r'\[(VIDEO|IMAGE|DOCUMENT|AUDIO):([^\]]+)\]', _reemplazar, texto, flags=re.IGNORECASE).strip()


def normalizar_etiquetas_multimedia(texto):
    """Salvavidas: convierte marcas de historial o nombres sin URL en la etiqueta real [TIPO:URL] para enviar el archivo."""
    if not texto:
        return ""

    def _reemplazar_marca(match):
        archivo = match.group(1).strip().lower()
        etiqueta = CATALOGO_ARCHIVOS_RESPALDO.get(archivo)
        if etiqueta:
            log(f"[SALVAVIDAS ARCHIVO] Etiqueta reconstruida automáticamente para {archivo}")
            return etiqueta
        return match.group(0)

    patron_respaldo = (
        r'(?:\[\s*(?:ARCHIVO\s+ENVIADO|DOCUMENT|IMAGE|VIDEO)\s*:\s*|\(\s*archivo\s+ya\s+enviado\s+antes\s*:\s*)'
        r'(bonos\.pdf|temario\.pdf|certificado\.png|video-plataforma\.mp4)'
        r'\s*(?:\]|\))'
    )
    return re.sub(patron_respaldo, _reemplazar_marca, texto, flags=re.IGNORECASE)


def esta_en_etapa_caso_b(numero_remitente, memoria):
    """True si es tráfico frío que ya vio temario.pdf pero aún NO vio el precio de $30 USD ni bonos ni link."""
    if not memoria:
        return False
    with semaforo:
        est = estado_remarketing.get(numero_remitente, {})
        if est.get("origen_landing") or est.get("precio_enviado") or est.get("link_enviado") or est.get("pago_confirmado"):
            return False

    historial_low = "\n".join(memoria).lower()
    if any(es_mensaje_landing(normalizar_texto(item)) for item in memoria if item.startswith("Cliente:")):
        return False
    if "temario.pdf" not in historial_low:
        return False
    if any(k in historial_low for k in ("$30", "30 usd", "bonos.pdf", "video-plataforma.mp4", "go.hotmart.com")):
        return False
    return True


def cliente_pide_avanzar_a_paso_3(texto_recibido):
    """True SOLO si el cliente pide precio/bonos/plataforma o confirma avanzar de forma limpia (sin consulta/objeción)."""
    texto_raw = (texto_recibido or "").strip()
    if not texto_raw:
        return False
    texto_norm = normalizar_texto(texto_raw)
    palabras = re.findall(r"[a-z0-9]+", texto_norm)
    set_palabras = set(palabras)

    claves_paso_3 = (
        "precio", "costo", "cuesta", "valor", "cuanto cuesta", "cuanto vale",
        "cuanto sale", "cuanto es", "cuanto seria", "a cuanto",
        "bono", "bonos", "plataforma", "promocion", "oferta", "descuento",
    )
    if any(k in texto_norm for k in claves_paso_3):
        return True

    if "?" in texto_raw or "¿" in texto_raw:
        return False

    if len(palabras) <= 7 and bool(set_palabras & PALABRAS_AFIRMATIVAS) and not (set_palabras & PALABRAS_BLOQUEO_CONFIRMACION):
        return True

    return False


def filtrar_multimedia_no_solicitada(
    texto,
    texto_recibido,
    memoria,
    origen_landing,
    link_enviado,
    pago_confirmado,
    hay_audio=False,
    bloquear_paso_3_prematuro=False,
):
    """
    Candado multimedia a 0 tokens:
    - Bloquea SIEMPRE `video-gancho.mp4` si ya hay historial o si viene de la landing.
    - En Etapa 2 (post-temario ante consulta/objeción), bloquea `bonos.pdf` y `video-plataforma.mp4` no solicitados.
    - En Modo Landing, Post-Link (Caso E) o Post-Pago bloquea cualquier archivo que el cliente
      NO haya pedido explícitamente en su mensaje actual (en audio se respeta la detección de Gemini).
    """
    if not texto or "[" not in texto:
        return texto

    texto_norm = normalizar_texto(texto_recibido)
    modo_estricto = bool(origen_landing or link_enviado or pago_confirmado)

    solicitud_por_archivo = {
        "temario.pdf": ("temario", "modulo", "pdf", "pensum", "archivo", "no me cargo", "no cargo"),
        "certificado.png": ("certificado", "diploma", "constancia", "titulo"),
        "bonos.pdf": ("bono", "regalo", "catalogo"),
        "video-plataforma.mp4": ("plataforma", "por dentro", "video", "como son las clases"),
    }

    patron = re.compile(
        r'\[(VIDEO|IMAGE|DOCUMENT|AUDIO):([^\]]+)\](?:[ \t]*\n(?:[ \t]*(?:🎥|👆\s*📄|👆|📄|🎓)[ \t]*)?)?',
        flags=re.IGNORECASE,
    )

    def _evaluar(match):
        url = match.group(2).strip()
        archivo = url.split("/")[-1].lower()

        # Nunca reenviar video de bienvenida si ya hay historial o viene de landing
        if archivo == "video-gancho.mp4" and (memoria or modo_estricto):
            log(f"[BLINDAJE MEDIA] Bloqueado {archivo} no autorizado.")
            return ""

        # En Etapa 2 (post-temario) no permitir lanzar Paso 3 ante consultas/objeciones sin pedido de precio/bonos
        if bloquear_paso_3_prematuro and not hay_audio and archivo in ("bonos.pdf", "video-plataforma.mp4"):
            log(f"[BLINDAJE MEDIA ETAPA 2] Bloqueado {archivo} prematuro ante consulta.")
            return ""

        # En Modo Landing, Post-Link o Post-Pago solo dejar pasar si el cliente pidió ese archivo
        if modo_estricto and not hay_audio:
            claves = solicitud_por_archivo.get(archivo, ())
            if not any(c in texto_norm for c in claves):
                log(f"[BLINDAJE MEDIA] Bloqueado {archivo} no solicitado en Landing/Post-Link/Post-Pago.")
                return ""

        return match.group(0)

    return patron.sub(_evaluar, texto)


def evitar_enlace_repetido(texto, texto_recibido, memoria, hay_audio=False):
    """Evita volver a pegar el enlace de Hotmart en turnos seguidos si ya se envió recientemente y el cliente no lo pidió."""
    if not texto or hay_audio or "go.hotmart.com" not in texto.lower() or not memoria:
        return texto

    ultimas_carla = [item for item in memoria if item.startswith("Tú:")][-3:]
    if not any("go.hotmart.com" in item.lower() for item in ultimas_carla):
        return texto

    texto_norm = normalizar_texto(texto_recibido)
    pide_enlace_otra_vez = (
        "link", "enlace", "url", "pasame", "enviame", "enviane", "mandame",
        "reenvia", "otra vez", "de nuevo", "nuevamente", "no me llega",
        "no lo veo", "no aparece", "no abre", "no carga", "donde pago",
        "donde entro", "como entro", "como ingreso", "quiero inscrib",
        "quiero pagar", "quiero comprar", "quiero matricular",
    )
    if any(k in texto_norm for k in pide_enlace_otra_vez):
        return texto

    parrafos = [p.strip() for p in re.split(r'\n\s*\n', texto) if p.strip()]
    parrafos_sin_link = [p for p in parrafos if "go.hotmart.com" not in p.lower()]

    if parrafos_sin_link and len(parrafos_sin_link) < len(parrafos):
        log("[BLINDAJE LINK] Enlace repetido omitido en turno consecutivo.")
        return "\n\n".join(parrafos_sin_link)

    return texto


def limpiar_formato_whatsapp(texto, cierre_respaldo="", quitar_saludo_repetido=False):
    """Bloquea fugas internas, limpia saludos repetidos, muletillas/'tu país'/'tu región'/'hoy', corrige **negritas** y ordena emojis tras '?'."""
    if not texto:
        return ""

    hubo_fuga = bool(PATRON_FUGA_CORCHETES.search(texto) or PATRON_FUGA_LINEA.search(texto))

    texto = PATRON_FUGA_CORCHETES.sub("", texto)
    texto = PATRON_FUGA_LINEA.sub("", texto)
    texto = PATRON_ETIQUETA_PREFIJO.sub("", texto)

    # Quitar saludos repetidos a mitad de conversación sin afectar remarketing ni primer saludo
    if quitar_saludo_repetido:
        texto = re.sub(
            r'^\s*¡?hola(?:\s+de\s+nuevo)?[!.,:;]*\s*(?:(?:👋|😊|✨)\s*)?([¡¿*]?)([a-záéíóúñA-ZÁÉÍÓÚÑ0-9])',
            lambda m: f"{m.group(1)}{m.group(2).upper()}",
            texto,
            count=1,
            flags=re.IGNORECASE,
        )

    # Blindaje automático a 0 tokens contra muletillas prohibidas y deslices de redacción
    texto = re.sub(
        r'^\s*Te\s+explico\s+con\s+total\s+naturalidad\s*:\s*([a-záéíóúñ])',
        lambda m: m.group(1).upper(),
        texto,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    texto = re.sub(
        r'^\s*Te\s+explico\s+con\s+total\s+naturalidad\s*:\s*',
        '',
        texto,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    texto = re.sub(
        r'^[ \t]*¡?(?:(?:ah|oh|s[íi])[ \t]*,?[ \t]*)?claro[ \t]+que[ \t]+s[íi][ \t]*[!.,:;]*[ \t]+([¡¿*]?)([a-záéíóúñ0-9])',
        lambda m: f"{m.group(1)}{m.group(2).upper()}",
        texto,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    texto = re.sub(
        r',?[ \t]*(?:para\s+que\s+pagues\s+(?:exactamente\s+)?)?lo\s+que\s+corresponde\s+a\s+tu\s+pa[íi]s\b',
        '',
        texto,
        flags=re.IGNORECASE,
    )
    texto = re.sub(r'[ \t]*\b(?:en|de|a|para|seg[úu]n)\s+tu\s+pa[íi]s\b', '', texto, flags=re.IGNORECASE)
    texto = re.sub(r'[ \t]*\b(?:en|de|a|para|por|seg[úu]n|x)\s+tu\s+regi[óo]n\b', '', texto, flags=re.IGNORECASE)
    texto = re.sub(
        r'\b(aprovechamos|desbloqueamos|empezamos|empezar|comenzar|iniciar|aseguramos|separamos|preparamos|inscribirte|inscribes)\s+hoy(?:\s+mismo)?\b',
        r'\1',
        texto,
        flags=re.IGNORECASE,
    )
    texto = re.sub(r'[ \t]*\b(?:desde|para|solo)\s+hoy(?:\s+mismo)?\b', '', texto, flags=re.IGNORECASE)
    texto = re.sub(r'[ \t]*\bhoy\s+mismo\b', '', texto, flags=re.IGNORECASE)
    texto = re.sub(r'¿\s*Te\s+avisas\b', '¿Me avisas', texto, flags=re.IGNORECASE)
    texto = re.sub(r'\bTe\s+avisas\b', 'Me avisas', texto, flags=re.IGNORECASE)

    texto = re.sub(r'\*\*([^*\n]+?)\*\*', r'*\1*', texto)
    texto = re.sub(
        r'\s*([✨🔥🎁💳🛡️😊📋🎓📲🏦👇👋📄🎥🛍️📩💻💫])\s*\?',
        r'? \1',
        texto,
    )
    texto = re.sub(r'[ \t]{2,}', ' ', texto)
    texto = re.sub(r'[ \t]+([,.;:?!])', r'\1', texto)
    texto = re.sub(r'\n[ \t]+', '\n', texto)
    texto = re.sub(r'[ \t]+\n', '\n', texto)
    texto = re.sub(r'\n{3,}', '\n\n', texto).strip()

    if hubo_fuga:
        log("[BLINDAJE FUGA] Directiva interna interceptada y eliminada antes de enviar a WhatsApp.")
        if cierre_respaldo and texto and "go.hotmart.com" not in texto.lower():
            ultimo_parrafo = texto.split("\n\n")[-1]
            if "?" not in ultimo_parrafo:
                texto = f"{texto}\n\n{cierre_respaldo}"

    return texto


def obtener_nota_etapa_caso_b(numero_remitente, memoria, media_recibida=None, texto_recibido=""):
    """
    Si el cliente está en tráfico frío en Etapa 2 (ya vio temario.pdf, aún NO vio $30 USD)
    y hace una consulta u objeción sin pedir precio/bonos, frena el Paso 3 prematuro y mantiene
    el puente compatible con el atajo gratis del Paso 3.
    """
    if media_recibida or not esta_en_etapa_caso_b(numero_remitente, memoria):
        return ""
    if cliente_pide_avanzar_a_paso_3(texto_recibido):
        return ""

    return (
        "GUÍA INTERNA DE ETAPA PARA ESTE TURNO (NO IMPRIMIR NI CITAR ESTA GUÍA): "
        "El cliente está en ETAPA 2 (ya vio temario.pdf, pero todavía NO pidió el precio ni los bonos; solo hizo una consulta u objeción). "
        "Responde ÚNICAMENTE su consulta u objeción de forma natural y con trato 100% neutro. "
        "TERMINANTEMENTE PROHIBIDO lanzar el Paso 3, enviar bonos.pdf, enviar video-plataforma.mp4 o mencionar el precio de $30 USD en este turno. "
        "Cierra en un último párrafo aparte con UNA sola pregunta corta y natural (variando el verbo inicial y el emoji final respecto al mensaje anterior) "
        "invitando a ver los *18 bonos*, la *plataforma por dentro* y el *precio promocional*."
    )


def obtener_nota_post_link(numero_remitente, memoria, media_recibida=None, texto_recibido=""):
    """
    Guía ligera de Copiloto Activo en etapa Post-Link (cuando link_enviado=True y pago_confirmado=False).
    Se apaga automáticamente ante adjuntos o señales de Post-Pago para no interferir con comprobantes ni accesos.
    """
    if not memoria or media_recibida:
        return ""

    with semaforo:
        est = estado_remarketing.get(numero_remitente, {})
        link_enviado = bool(est.get("link_enviado"))
        pago_confirmado = bool(est.get("pago_confirmado"))

    historial_low = "\n".join(memoria).lower()
    if pago_confirmado or not (link_enviado or "go.hotmart.com" in historial_low):
        return ""

    texto_norm = normalizar_texto(texto_recibido)
    set_palabras = set(re.findall(r"[a-z0-9]+", texto_norm))
    if (
        bool(set_palabras & DISPARADORES_POSTPAGO_PALABRAS)
        or bool(re.search(r"\bhp\d+", texto_norm))
        or any(k in texto_norm for k in DISPARADORES_POSTPAGO)
    ):
        return ""

    if es_cortesia_o_aviso_postlink(texto_recibido):
        return (
            "GUÍA INTERNA DE POST-LINK PARA ESTE TURNO (NO IMPRIMIR NI CITAR ESTA GUÍA): "
            "El cliente YA tiene su enlace oficial arriba y acaba de enviar una respuesta corta de cortesía o confirmación de que va a inscribirse. "
            "NO te despidas en frío (PROHIBIDO decir 'cuando estés lista' ni 'para cuando gustes'), NO vuelvas a vender, NO pegues el enlace otra vez y NO repitas 'Comunidad VIP' si ya salió en los últimos 2 mensajes. "
            "Responde cálida y con trato 100% neutro confirmando que quedas aquí pendiente mientras completa su inscripción, "
            "y cierra en párrafo aparte con una frase corta y variada de apoyo activo (por ejemplo, preguntando si pudo abrir bien el enlace o recordando que si surge cualquier duda en pantalla puede escribirte o enviar una captura para guiar al instante)."
        )

    return (
        "GUÍA INTERNA DE POST-LINK PARA ESTE TURNO (NO IMPRIMIR NI CITAR ESTA GUÍA): "
        "El cliente YA tiene su enlace oficial arriba (ETAPA POST-LINK / CASO E). "
        "Resuelve su consulta o duda de frente (sin 'Sí,' en preguntas abiertas y con trato 100% neutro), NO vuelvas a pegar el enlace salvo que lo pida expresamente, "
        "NO repitas 'Comunidad VIP' ni '18 bonos' como relleno, y cierra en párrafo aparte con una frase corta y variada de acompañamiento real en el proceso de pago (ofreciendo guía paso a paso o revisar captura si se traba)."
    )


def obtener_nota_rotacion_caso_d(numero_remitente, memoria, media_recibida=None, texto_recibido=""):
    """
    Si el cliente ya vio temario + precio de $30 USD (Paso 3) —o está en MODO LANDING— y aún NO recibió el link ni pagó,
    devuelve (nota_caso_d, cierre_respaldo) con la palanca de cierre del turno evitando repetir temas recién tocados o consultados.
    Se apaga automáticamente ante pedido de enlace/inscripción, confirmaciones afirmativas o salidas corteses.
    """
    if not memoria or media_recibida:
        return "", ""

    texto_raw = (texto_recibido or "").strip()
    texto_norm = normalizar_texto(texto_raw)
    palabras = re.findall(r"[a-z0-9]+", texto_norm)
    set_palabras = set(palabras)

    # 1. Apagar ante salidas corteses o "lo voy a pensar"
    salidas_corteses = (
        "gracias por la info", "muchas gracias", "ok gracias", "okey gracias",
        "entendido gracias", "lo voy a pensar", "lo pensare", "lo reviso",
        "lo voy a revisar", "te aviso", "luego te escribo", "despues te escribo",
        "mas adelante", "por ahora no", "no gracias",
    )
    if any(s in texto_norm for s in salidas_corteses) or texto_norm in ("gracias", "ok, gracias", "vale, gracias", "vale gracias"):
        return "", ""

    # 2A. Apagar INMEDIATAMENTE ante pedido directo de enlace o pregunta de cómo inscribirse (deja libre el Paso 4)
    pide_inscripcion_o_link = (
        "link", "enlace", "quiero pagar", "quiero inscrib", "quiero matricular",
        "quiero comprar", "como me inscrib", "como me escrib", "como me incrib",
        "como me matricul", "como inscrib", "como empiezo", "como compro",
        "como hago para inscrib", "como hago para comprar", "donde pago",
        "donde me inscrib", "donde me escrib", "donde compro",
        "ningun enlace", "ningun link", "falta el enlace", "falta el link",
    )
    if any(k in texto_norm for k in pide_inscripcion_o_link):
        return "", ""

    # 2B. Apagar ante confirmaciones afirmativas cortas, "ninguna duda"/"todo claro" tras cierre doble, o elección directa de método
    es_pregunta = ("?" in texto_raw) or ("¿" in texto_raw) or any(
        p in texto_norm for p in ("se puede", "puedo", "aceptan", "tienen", "como ", "cuanto", "cuando", "donde", "cual", "necesito", "incluye", "dura")
    )
    if not es_pregunta and palabras:
        ultima_carla = ""
        for item in reversed(memoria):
            if item.startswith("Tú:"):
                ultima_carla = normalizar_texto(item)
                break
        carla_pregunto_freno = any(
            k in ultima_carla
            for k in ("te frena", "frena tu decision", "te genero duda", "alguna duda puntual", "cual es esa duda")
        )
        carla_cierre_doble = any(
            k in ultima_carla
            for k in ("alguna otra duda", "algun otro detalle", "todo claro por aqui", "o tienes alguna duda")
        )
        sin_dudas_avanza = (
            len(palabras) <= 6
            and carla_cierre_doble
            and any(
                k in texto_norm
                for k in ("ninguna", "sin dudas", "sin duda", "no tengo dudas", "no tengo duda", "todo claro", "todo bien")
            )
        )
        confirma_metodo_directo = any(
            k in texto_norm
            for k in (
                "con yape", "con tarjeta", "con pagoefectivo", "con paypal", "con pay pal",
                "con oxxo", "con oxo", "con nequi", "con neki", "con pse", "con bancolombia",
                "con efecty", "con spei", "con mercado pago", "con mercadopago",
                "con sencillito", "con mach", "con servipag", "con sepa", "con debito bancario",
                "con transferencia",
            )
        )
        es_confirmacion_corta = (
            len(palabras) <= 6
            and bool(set_palabras & PALABRAS_AFIRMATIVAS)
            and not (set_palabras & {"no", "pero", "aunque", "duda", "consulta", "pregunta"})
        )
        if confirma_metodo_directo or sin_dudas_avanza or (es_confirmacion_corta and not carla_pregunto_freno):
            return "", ""

    with semaforo:
        est = estado_remarketing.get(numero_remitente, {})
        if est.get("link_enviado") or est.get("pago_confirmado"):
            return "", ""
        origen_landing = bool(est.get("origen_landing"))

    historial_low = "\n".join(memoria).lower()
    if "go.hotmart.com" in historial_low:
        return "", ""

    es_landing = origen_landing or any(
        es_mensaje_landing(normalizar_texto(item))
        for item in memoria
        if item.startswith("Cliente:")
    )

    if es_landing:
        # En Modo Landing se rota el cierre tras el saludo inicial sin exigir temario/bonos
        respuestas_carla = [item for item in memoria if item.startswith("Tú:")]
        turnos_post_precio = max(0, len(respuestas_carla) - 1)
    else:
        # En tráfico frío confirmar que ya pasó por temario y Paso 3 (precio $30 USD + bonos/plataforma)
        if "temario.pdf" not in historial_low:
            return "", ""
        tiene_precio = ("$30" in historial_low or "30 usd" in historial_low)
        if not (tiene_precio and ("bonos.pdf" in historial_low or "video-plataforma.mp4" in historial_low)):
            return "", ""

        idx_paso_precio = -1
        for i, item in enumerate(memoria):
            low = item.lower()
            if item.startswith("Tú:") and ("$30" in low or "30 usd" in low) and ("bonos.pdf" in low or "video-plataforma.mp4" in low):
                idx_paso_precio = i
                break

        if idx_paso_precio == -1:
            return "", ""

        turnos_post_precio = sum(1 for item in memoria[idx_paso_precio + 1:] if item.startswith("Tú:"))

    # Evitar repetir palancas que Carla mencionó en sus últimos 2 mensajes O que el cliente acaba de preguntar ahora
    contexto_evitar = normalizar_texto(
        "\n".join([item for item in memoria if item.startswith("Tú:")][-2:]) + "\n" + texto_raw
    )
    base_idx = turnos_post_precio % len(ROTACION_CASO_D)
    idx_elegido = base_idx
    for offset in range(len(ROTACION_CASO_D)):
        cand = (base_idx + offset) % len(ROTACION_CASO_D)
        claves_evitar = ROTACION_CASO_D[cand][3]
        if not any(c in contexto_evitar for c in claves_evitar):
            idx_elegido = cand
            break

    verbo, palanca, emoji, _ = ROTACION_CASO_D[idx_elegido]
    cierre_respaldo = f"{verbo.rstrip('.')} {palanca}? {emoji}"

    nota_caso_d = (
        "GUÍA INTERNA DE CIERRE PARA ESTE TURNO (NO IMPRIMIR NI CITAR ESTA GUÍA): "
        "Si el cliente NO pide enlace, NO pregunta cómo inscribirse ni confirma avanzar (Paso 4), "
        "y NO dice 'lo voy a pensar' ni se despide con cortesía, "
        f"termina en un último párrafo aparte con UNA pregunta natural y neutra que empiece con '{verbo}', "
        f"enfoque SOLO esta palanca: {palanca}, y termine con '? {emoji}'. "
        "Varía siempre tu redacción sin copiar cierres anteriores ni usar 'hoy' o género femenino hacia el cliente."
    )
    return nota_caso_d, cierre_respaldo


def detectar_paso_gratis(texto_recibido, media_recibida, memoria):
    """
    Devuelve (identificador_paso, respuesta_fija) SOLO cuando es 100% seguro responder sin IA.
    Ante cualquier pregunta, duda concreta, objeción, interés parcial o adjunto devuelve (None, None) para pasar a Gemini.
    """
    if media_recibida:
        return None, None

    texto_raw = (texto_recibido or "").strip()
    if not texto_raw or "?" in texto_raw or "¿" in texto_raw:
        return None, None

    texto_norm = normalizar_texto(texto_raw)
    palabras = re.findall(r"[a-z0-9]+", texto_norm)
    if not palabras:
        return None, None

    set_palabras = set(palabras)

    # --- CLIENTE NUEVO (SIN HISTORIAL PREVIO) ---
    if not memoria:
        # 1) MODO LANDING GRATIS: solo si envió la frase prellenada sin agregar aún su duda puntual
        if es_mensaje_landing(texto_norm):
            tiene_consulta_extra = (
                len(palabras) > 18
                or bool(set_palabras & BLOQUEO_PASO_1_PALABRAS)
                or any(b in texto_norm for b in BLOQUEO_PASO_1_FRASES)
            )
            if tiene_consulta_extra:
                return None, None
            return "LANDING", TEXTO_LANDING_INICIO

        # 2) PASO 1 GRATIS: tráfico frío nuevo con mensaje del anuncio o saludo genérico
        if len(palabras) > 28 or len(texto_norm) > 220:
            return None, None
        if (
            (set_palabras & BLOQUEO_PASO_1_PALABRAS)
            or any(b in texto_norm for b in BLOQUEO_PASO_1_FRASES)
            or any(b in texto_norm for b in BLOQUEO_EXTRA_SOLO_FRIO)
        ):
            return None, None
        if len(palabras) <= 3 or any(s in texto_norm for s in SALUDOS_PASO_1):
            return 1, TEXTO_PASO_1
        return None, None

    # --- PASOS 2 Y 3 GRATIS: Solo confirmaciones cortas y limpias al paso inmediato anterior ---
    if len(palabras) > 7:
        return None, None

    if set_palabras & PALABRAS_BLOQUEO_CONFIRMACION:
        return None, None

    ultima_carla = ""
    for item in reversed(memoria):
        if item.startswith("Tú:"):
            ultima_carla = normalizar_texto(item)
            break

    if not ultima_carla:
        return None, None

    historial_unido = normalizar_texto("\n".join(memoria))
    es_afirmativa = bool(set_palabras & PALABRAS_AFIRMATIVAS)

    # Paso 1 -> Paso 2 (Puente + Temario + Certificado)
    if "crear tu propia marca" in ultima_carla and "negocio rentable" in ultima_carla:
        if "temario.pdf" in historial_unido or "certificado.png" in historial_unido:
            return None, None
        if (es_afirmativa or "temario" in set_palabras) and not (
            set_palabras & {"precio", "costo", "valor", "bonos", "bono", "plataforma"}
        ):
            return 2, TEXTO_PASO_2
        return None, None

    # Paso 2 -> Paso 3 (Bonos + Plataforma + Precio y Seguridad)
    if "precio promocional" in ultima_carla and "18 bonos" in ultima_carla and "plataforma por dentro" in ultima_carla:
        if "bonos.pdf" in historial_unido or "video-plataforma.mp4" in historial_unido:
            return None, None
        if es_afirmativa or bool(set_palabras & {"precio", "costo", "valor", "oferta", "bonos", "promocion"}):
            return 3, TEXTO_PASO_3
        return None, None

    return None, None


def seleccionar_anexos(numero_remitente, texto_recibido, media_recibida, secciones, memoria=None):
    """Inyecta dinámicamente solo los sub-anexos necesarios para este turno (reduce ~50% de tokens)."""
    memoria = memoria or []
    texto_norm = normalizar_texto(texto_recibido)
    set_palabras = set(re.findall(r"[a-z0-9]+", texto_norm))
    hay_media = bool(media_recibida)
    hay_audio = bool(media_recibida and any(m.get("media_type") == "audio" for m in media_recibida))

    with semaforo:
        est = estado_remarketing.get(numero_remitente, {})
        origen_landing = bool(est.get("origen_landing"))
        precio_enviado = bool(est.get("precio_enviado"))
        link_enviado = bool(est.get("link_enviado"))
        pago_confirmado = bool(est.get("pago_confirmado"))

    historial_low = "\n".join(memoria).lower()
    es_landing = origen_landing or es_mensaje_landing(texto_norm) or any(
        es_mensaje_landing(normalizar_texto(item)) for item in memoria if item.startswith("Cliente:")
    )
    ya_vio_temario = "temario.pdf" in historial_low
    ya_vio_precio = precio_enviado or ("$30" in historial_low or "30 usd" in historial_low)
    link_enviado_real = link_enviado or ("go.hotmart.com" in historial_low)

    # 1. EMBUDO FRÍO: solo en tráfico frío mientras falte temario o precio (nunca en Landing ni Post-Link)
    usar_embudo_frio = (
        (not es_landing)
        and (not link_enviado_real)
        and (not pago_confirmado)
        and (not (ya_vio_temario and ya_vio_precio))
    )

    # 2. TEMARIO
    usar_temario = hay_audio or any(k in texto_norm for k in DISPARADORES_TEMARIO)

    # 3. PAGOS MODULARES (pagos_base / yape_plin / pagoefectivo)
    es_consulta_solo_entrega = any(
        k in texto_norm for k in ("como llega", "como me llega", "como llevo", "como recibo", "como accedo")
    )
    es_cortesia_postlink = link_enviado_real and (not pago_confirmado) and es_cortesia_o_aviso_postlink(texto_recibido)

    usar_yape_plin = hay_media or any(k in texto_norm for k in DISPARADORES_YAPE_PLIN)
    usar_pagoefectivo = (
        hay_media
        or bool(set_palabras & DISPARADORES_PAGOEFECTIVO_PALABRAS)
        or any(k in texto_norm for k in DISPARADORES_PAGOEFECTIVO)
    )
    usar_pagos_base = (
        hay_media
        or bool(set_palabras & DISPARADORES_PAGOS_BASE_PALABRAS)
        or any(k in texto_norm for k in DISPARADORES_PAGOS_BASE)
    )

    # En Post-Link ante una duda o traba (sin ser cortesía simple), activa pagos_base y hereda Yape/PagoEfectivo recientes
    if link_enviado_real and (not pago_confirmado) and (not es_cortesia_postlink) and (not es_consulta_solo_entrega):
        tiene_duda_checkout = (
            ("?" in (texto_recibido or ""))
            or ("¿" in (texto_recibido or ""))
            or any(
                k in texto_norm
                for k in (
                    "necesito ayuda", "me ayudas", "ayudame", "paso", "ahora",
                    "pantalla", "hago", "boton", "error", "no puedo",
                    "no me deja", "trabo", "trabado", "pago", "pagar",
                )
            )
        )
        if tiene_duda_checkout:
            usar_pagos_base = True
            contexto_reciente = normalizar_texto("\n".join(memoria[-4:]))
            if any(k in contexto_reciente for k in ("yap", "plin", "aprobar compras", "confirmar pago", "solicitar aprob")):
                usar_yape_plin = True
            if any(k in contexto_reciente for k in ("pagoefectivo", "pago efectivo", "codigo cip", "cip", "tambo", "kasnet")):
                usar_pagoefectivo = True

    # Evitar disparar pagos_base en consultas puras de entrega o cortesías post-link sin mención de método/moneda
    if (es_consulta_solo_entrega or es_cortesia_postlink) and not hay_media:
        if not any(
            k in texto_norm
            for k in ("tarjet", "paypal", "efectivo", "dolar", "moneda", "soles", "pesos", "efecty", "nequi", "oxxo")
        ):
            usar_pagos_base = False

    # 4. POST-PAGO (independiente de link_enviado para atender compradores directos de la web)
    usar_postpago = (
        hay_media
        or pago_confirmado
        or bool(set_palabras & DISPARADORES_POSTPAGO_PALABRAS)
        or bool(re.search(r"\bhp\d+", texto_norm))
        or any(k in texto_norm for k in DISPARADORES_POSTPAGO)
    )

    orden_anexos = (
        ("embudo_frio", usar_embudo_frio),
        ("temario", usar_temario),
        ("pagos_base", usar_pagos_base),
        ("yape_plin", usar_yape_plin),
        ("pagoefectivo", usar_pagoefectivo),
        ("postpago", usar_postpago),
    )

    bloques = []
    nombres = []
    for clave, activo in orden_anexos:
        if activo and secciones.get(clave):
            bloques.append(secciones[clave])
            nombres.append(clave)

    return "\n\n".join(bloques), nombres


def esta_bot_pausado(telefono):
    with semaforo:
        cliente = clientes_panel.get(telefono)
        return bool(cliente and cliente.get("estado_bot") == "PAUSADO")


def _cancelar_timer_remarketing_locked(telefono):
    """Debe llamarse únicamente cuando `semaforo` ya está adquirido."""
    t = timers_remarketing.pop(telefono, None)
    if t:
        t.cancel()


def cancelar_timer_remarketing(telefono):
    with semaforo:
        _cancelar_timer_remarketing_locked(telefono)


def _obtener_estado_rmk_locked(telefono):
    """Debe llamarse únicamente cuando `semaforo` ya está adquirido."""
    if telefono not in estado_remarketing:
        estado_remarketing[telefono] = {
            "origen_landing": False,
            "precio_enviado": False,
            "link_enviado": False,
            "pago_confirmado": False,
            "enviado_post_precio": False,
            "enviado_post_link": False,
            "ultima_interaccion_cliente": time.time(),
        }
    return estado_remarketing[telefono]


def registrar_actividad_cliente_rmk(telefono, texto_cliente=""):
    """Cancela cualquier remarketing pendiente y actualiza origen landing o estado de pago."""
    texto_norm = normalizar_texto(texto_cliente)
    senales_no_pago_cliente = (
        "no he pag",
        "no pague",
        "no lo he pag",
        "todavia no pag",
        "todavia no he pag",
        "aun no pag",
        "aun no he pag",
        "no hice el pago",
        "no realice el pago",
        "sin pagar",
    )
    senales_pago_cliente = (
        "ya pagu",
        "ya lo pagu",
        "ya hice el pago",
        "ya cancel",
        "ya lo cancel",
        "ya yape",
        "ya lo yape",
        "ya deposit",
        "ya transfer",
        "ya compr",
        "ya me inscrib",
        "ya me lleg",
        "acceder a mi producto",
        "mis compras",
        "no me llega el correo",
    )
    with semaforo:
        _cancelar_timer_remarketing_locked(telefono)
        est = _obtener_estado_rmk_locked(telefono)
        est["ultima_interaccion_cliente"] = time.time()
        if es_mensaje_landing(texto_norm):
            est["origen_landing"] = True
        if any(s in texto_norm for s in senales_no_pago_cliente):
            est["pago_confirmado"] = False
        elif any(s in texto_norm for s in senales_pago_cliente):
            est["pago_confirmado"] = True


def actualizar_y_programar_remarketing(telefono, respuesta_carla):
    """Actualiza la etapa comercial según la respuesta de Carla y programa 1 toque de 2 horas por etapa (Precio/Landing o Link)."""
    resp_low = (respuesta_carla or "").lower()

    senales_precio = ("$30", "30 usd", "bonos.pdf", "go.hotmart.com")
    senales_link = ("go.hotmart.com",)
    senales_post_pago = (
        "activados automáticamente",
        "activan automáticamente",
        "quedan activados",
        "quedaron activados",
        "ya generaste tu código",
        "acceder a mi producto",
        "bonus - comunidad de apoyo",
        "grupos de apoyo",
        "cambio del correo electrónico",
        "qué alegría que ya estés adentro",
        "celebremos",
    )

    fila_para_guardar = None
    with semaforo:
        est = _obtener_estado_rmk_locked(telefono)

        if any(s in resp_low for s in senales_precio) or est.get("origen_landing"):
            est["precio_enviado"] = True
        if any(s in resp_low for s in senales_link):
            est["link_enviado"] = True
        if any(s in resp_low for s in senales_post_pago):
            est["pago_confirmado"] = True

        fila_para_guardar = _construir_fila_cliente_locked(telefono)

        cli = clientes_panel.get(telefono)
        pausado = bool(cli and cli.get("estado_bot") == "PAUSADO")

        modo = "POST_LINK" if est["link_enviado"] else "POST_PRECIO"
        ya_enviado_etapa = est["enviado_post_link"] if modo == "POST_LINK" else est["enviado_post_precio"]

        # Solo programa si vio precio/landing o link, no pagó, no está pausado y aún no recibió seguimiento en ESTA etapa
        if pausado or est["pago_confirmado"] or ya_enviado_etapa or not (est["precio_enviado"] or est["link_enviado"]):
            _cancelar_timer_remarketing_locked(telefono)
        else:
            # Calcular hora exacta respetando horario humano de Lima (8:30 a.m. a 10:00 p.m.)
            ahora = datetime.now(TZ_PERU)
            objetivo = ahora + timedelta(minutes=REMARKETING_MINUTOS)

            inicio_hoy = objetivo.replace(
                hour=REMARKETING_HORA_INICIO[0],
                minute=REMARKETING_HORA_INICIO[1],
                second=0,
                microsecond=0,
            )
            fin_hoy = objetivo.replace(
                hour=REMARKETING_HORA_FIN[0],
                minute=REMARKETING_HORA_FIN[1],
                second=0,
                microsecond=0,
            )

            if objetivo < inicio_hoy:
                objetivo = inicio_hoy
            elif objetivo >= fin_hoy:
                objetivo = (objetivo + timedelta(days=1)).replace(
                    hour=REMARKETING_HORA_INICIO[0],
                    minute=REMARKETING_HORA_INICIO[1],
                    second=0,
                    microsecond=0,
                )

            # Verificar que el envío programado siga dentro de la ventana gratis de 24h de Meta
            ultimo_ts = est.get("ultima_interaccion_cliente", time.time())
            if (objetivo.timestamp() - ultimo_ts) > VENTANA_META_SEGUNDOS:
                _cancelar_timer_remarketing_locked(telefono)
                log(f"[REMARKETING OMITIDO] Caería fuera de la ventana de 24h de Meta para {telefono}")
            else:
                segundos_espera = max(1.0, (objetivo - ahora).total_seconds())
                _cancelar_timer_remarketing_locked(telefono)

                nuevo_timer = threading.Timer(segundos_espera, ejecutar_remarketing, args=[telefono])
                nuevo_timer.daemon = True
                timers_remarketing[telefono] = nuevo_timer
                nuevo_timer.start()

                log(f"[REMARKETING PROGRAMADO] {telefono} ({modo}) para {objetivo.strftime('%d/%m %H:%M')} ({int(segundos_espera)}s)")

    if fila_para_guardar:
        encolar_tarea_supabase("upsert_cliente", fila_para_guardar)


def llamar_gemini_api(
    instruccion_sistema, prompt_usuario, partes_adjuntas=None, temperatura=0.4, permitir_fallback_texto=True
):
    """Llama a Gemini 3.5 Flash-Lite usando systemInstruction (con respaldo defensivo si el endpoint lo rechaza)."""
    url_gemini = f"https://generativelanguage.googleapis.com/v1/models/gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"
    headers_gemini = {"Content-Type": "application/json"}
    parts_payload = [{"text": prompt_usuario}] + (partes_adjuntas or [])

    payload = {
        "systemInstruction": {"parts": [{"text": instruccion_sistema}]},
        "contents": [{"role": "user", "parts": parts_payload}],
        "generationConfig": {"temperature": temperatura},
    }

    res = None
    for intento in range(2):
        try:
            res = requests.post(url_gemini, headers=headers_gemini, json=payload, timeout=(10, 30))
            if res.status_code == 200:
                return res
            log(f"[GEMINI ERROR] Intento {intento + 1} HTTP {res.status_code}: {res.text[:250]}")
            if res.status_code == 400 and "system" in res.text.lower() and intento == 0:
                log("[GEMINI] Reintentando con prompt combinado por compatibilidad de systemInstruction.")
                payload = {
                    "contents": [{"parts": [{"text": f"{instruccion_sistema}\n\n{prompt_usuario}"}] + (partes_adjuntas or [])}],
                    "generationConfig": {"temperature": temperatura},
                }
                continue
            if res.status_code in (429, 500, 502, 503, 504) and intento == 0:
                time.sleep(2.0)
                continue
            break
        except requests.exceptions.RequestException as e:
            log(f"[GEMINI EXCEPCION] Intento {intento + 1}: {e}")
            if intento == 0:
                time.sleep(2.0)
                continue

    if (res is None or res.status_code != 200) and partes_adjuntas and permitir_fallback_texto:
        log("[GEMINI] Reintentando solo con texto tras fallo con adjunto.")
        payload_fallback = {
            "systemInstruction": {"parts": [{"text": instruccion_sistema}]},
            "contents": [{"role": "user", "parts": [{"text": prompt_usuario}]}],
            "generationConfig": {"temperature": temperatura},
        }
        try:
            res = requests.post(url_gemini, headers=headers_gemini, json=payload_fallback, timeout=(10, 25))
        except requests.exceptions.RequestException as e:
            log(f"[GEMINI FALLBACK EXCEPCION] {e}")

    return res


def ejecutar_remarketing(numero_remitente):
    """Genera con Gemini un seguimiento humano contextual y lo guarda en el historial para continuar el flujo."""
    global historial_conversaciones

    with semaforo:
        timers_remarketing.pop(numero_remitente, None)
        if numero_remitente not in candados_clientes:
            candados_clientes[numero_remitente] = threading.Lock()
        candado_cliente = candados_clientes[numero_remitente]

    if not candado_cliente.acquire(timeout=45):
        log(f"[REMARKETING ERROR] Timeout esperando candado para {numero_remitente}")
        return

    try:
        with semaforo:
            cli = clientes_panel.get(numero_remitente)
            if cli and cli.get("estado_bot") == "PAUSADO":
                return
            if numero_remitente in buzon_mensajes and buzon_mensajes[numero_remitente]:
                return

            est = estado_remarketing.get(numero_remitente)
            if not est or est.get("pago_confirmado"):
                return
            if not (est.get("precio_enviado") or est.get("link_enviado")):
                return

            modo = "POST_LINK" if est.get("link_enviado") else "POST_PRECIO"
            ya_enviado_etapa = est.get("enviado_post_link") if modo == "POST_LINK" else est.get("enviado_post_precio")
            if ya_enviado_etapa:
                return

            ultimo_ts_al_iniciar = est.get("ultima_interaccion_cliente", 0)
            if (time.time() - ultimo_ts_al_iniciar) > VENTANA_META_SEGUNDOS:
                log(f"[REMARKETING CANCELADO] Ventana 24h vencida para {numero_remitente}")
                return

            memoria = list(historial_conversaciones.get(numero_remitente, []))

        if not GEMINI_API_KEY:
            log("[REMARKETING ERROR] GEMINI_API_KEY no configurada.")
            return

        secciones = cargar_prompt_modular()
        instruccion_base = secciones["nucleo"]
        texto_historial = "Últimos mensajes de contexto:\n" + "\n".join(memoria) if memoria else ""

        if modo == "POST_PRECIO":
            orden_interna = (
                "\n\nGUÍA INTERNA DE SEGUIMIENTO (NO IMPRIMIR NI MENCIONAR AL CLIENTE): "
                "Han pasado 2 horas desde tu último mensaje y el prospecto no ha respondido. "
                "Ya conoce el precio promocional de *$30 USD* (o revisó la página del programa 3x1), pero todavía no pidió el enlace oficial. "
                "Redacta UN solo mensaje de seguimiento por WhatsApp (SOLO TEXTO, sin etiquetas [VIDEO]/[DOCUMENT]/[IMAGE] y SIN pegar el enlace todavía) "
                "sonando 100% humana, cercana, natural, breve (2 a 3 párrafos cortos) y con trato 100% neutro hacia el cliente (sin asumir género femenino ni masculino). "
                "PROHIBIDO hablar de cupos, últimos lugares, 'solo hoy', 'hoy mismo', 'tu país', 'tu región' o mencionar métodos locales puntuales como Yape, PagoEfectivo, Nequi u OXXO si el cliente no los nombró antes. "
                "Ten en cuenta lo último que conversaron para NO repetir exactamente las mismas frases, y apóyate con naturalidad en estos dos alivios complementarios: "
                "1) Que no necesita gastar en máquinas caras ni talleres costosos porque puede empezar con implementos sencillos que ya tiene en cocina y avanzar a su ritmo desde casa, con *6 meses de acompañamiento en nuestra Comunidad VIP*. "
                "2) Que cuenta con el respaldo de los *7 días de garantía* en *Hotmart* si desea probar las clases por dentro sin riesgo. "
                "Deja el último párrafo SOLO para una pregunta breve y empática invitando a contarte con confianza si hay alguna duda puntual sobre los materiales, las clases o el pago que todavía te frena."
            )
        else:
            orden_interna = (
                "\n\nGUÍA INTERNA DE SEGUIMIENTO (NO IMPRIMIR NI MENCIONAR AL CLIENTE): "
                "Han pasado 2 horas desde tu último mensaje y el prospecto no ha respondido. "
                "Ya recibió el enlace oficial de Hotmart, pero todavía no ha confirmado su pago. "
                "Redacta UN solo mensaje de seguimiento por WhatsApp (SOLO TEXTO, sin etiquetas [VIDEO]/[DOCUMENT]/[IMAGE] y SIN volver a pegar la URL del enlace) "
                "sonando 100% humana, cercana, breve (2 a 3 párrafos cortos) y con trato 100% neutro hacia el cliente. "
                "PROHIBIDO hablar de cupos, 'solo hoy', 'hoy mismo', 'tu país' o 'tu región', y PROHIBIDO mencionar Yape, PagoEfectivo, Nequi u OXXO salvo que el cliente los haya mencionado antes en el historial. "
                "Retoma el hilo natural según lo último que hablaron (por ejemplo el método de pago que mencionó): "
                "pregunta con naturalidad si pudo abrir bien el enlace o si le apareció algún detalle en pantalla, "
                "recuerda brevemente que su pago entra directo por *Hotmart* con total seguridad y cuenta con *7 días de garantía* para revisar el programa por dentro con tranquilidad, "
                "y cierra en el último párrafo SOLO ofreciendo ayuda inmediata si se trabó en algún paso con su *tarjeta de débito*, *tarjeta de crédito*, *PayPal* o *medios de pago locales*."
            )

        prompt_rmk = f"{texto_historial}{orden_interna}".strip()
        res = llamar_gemini_api(instruccion_base, prompt_rmk, temperatura=0.25)

        if res is None or res.status_code != 200:
            return

        data = res.json()
        usage = data.get("usageMetadata") or {}
        log(
            f"[TOKENS RMK {numero_remitente}] entrada={usage.get('promptTokenCount', 0)} | "
            f"cache={usage.get('cachedContentTokenCount', 0)} | "
            f"salida={usage.get('candidatesTokenCount', 0)}"
        )

        candidates = data.get("candidates") or []
        parts = (candidates[0].get("content", {}).get("parts") or []) if candidates else []
        texto_rmk = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()

        # Limpieza defensiva: el remarketing de 2 horas es siempre solo texto
        texto_rmk = re.sub(r'\[(VIDEO|IMAGE|DOCUMENT|AUDIO):[^\]]+\]', '', texto_rmk, flags=re.IGNORECASE).strip()
        texto_rmk = limpiar_formato_whatsapp(texto_rmk)
        if not texto_rmk:
            return

        # Revalidación final antes de enviar (por si el cliente escribió o pausaste mientras Gemini pensaba)
        with semaforo:
            cli = clientes_panel.get(numero_remitente)
            if cli and cli.get("estado_bot") == "PAUSADO":
                return
            if numero_remitente in buzon_mensajes and buzon_mensajes[numero_remitente]:
                return
            est = estado_remarketing.get(numero_remitente)
            if not est or est.get("pago_confirmado"):
                return
            ya_enviado_etapa = est.get("enviado_post_link") if modo == "POST_LINK" else est.get("enviado_post_precio")
            if ya_enviado_etapa:
                return
            if est.get("ultima_interaccion_cliente", 0) != ultimo_ts_al_iniciar:
                return

        exito = enviar_mensaje_whatsapp(numero_remitente, texto_rmk)
        if exito:
            with semaforo:
                est = _obtener_estado_rmk_locked(numero_remitente)
                if modo == "POST_LINK":
                    est["enviado_post_link"] = True
                else:
                    est["enviado_post_precio"] = True
                memoria_actual = list(historial_conversaciones.get(numero_remitente, []))
                memoria_actual.append(f"Tú: {compactar_para_historial(texto_rmk)}")
                historial_conversaciones[numero_remitente] = memoria_actual[-20:]

            registrar_interaccion(
                telefono=numero_remitente,
                remitente="CARLA",
                texto=texto_rmk,
                tipo="text",
            )
            log(f"[REMARKETING ENVIADO] {numero_remitente} ({modo})")
    except Exception:
        log(f"[REMARKETING EXCEPCION] {traceback.format_exc()}")
    finally:
        candado_cliente.release()


def registrar_interaccion(telefono, remitente, texto, tipo="text", media_id="", nombre="", forzar_etapa=None):
    """Guarda instantáneamente en RAM y encola la persistencia ordenada en Supabase."""
    fecha = ahora_peru()
    orden = time.time()
    remitente_norm = remitente.upper()
    resumen = (texto or "").replace("\n", " ").strip()
    if not resumen and tipo == "image":
        resumen = "[Imagen]"
    elif not resumen and tipo == "document":
        resumen = "[Documento]"
    elif not resumen and tipo == "audio":
        resumen = "[Nota de voz]"
    resumen = resumen[:120]
    media_type_final = tipo if media_id else "text"

    with semaforo:
        cli = clientes_panel.get(telefono)
        if not cli:
            cli = {
                "telefono": telefono,
                "nombre": nombre or telefono,
                "estado_bot": "ACTIVO",
                "etapa": "Nuevo",
                "ultimo_mensaje": resumen,
                "ultima_fecha": fecha,
                "notas": "",
                "no_leidos": 0,
                "_orden": orden,
            }
            clientes_panel[telefono] = cli
        else:
            if nombre and nombre != telefono:
                cli["nombre"] = nombre
            cli["ultimo_mensaje"] = resumen
            cli["ultima_fecha"] = fecha
            cli["_orden"] = orden

        if forzar_etapa and cli["etapa"] in ("Nuevo", "Interesado"):
            cli["etapa"] = forzar_etapa

        if remitente_norm == "CLIENTE":
            cli["no_leidos"] = cli.get("no_leidos", 0) + 1

        if telefono not in mensajes_panel:
            mensajes_panel[telefono] = []

        mensajes_panel[telefono].append({
            "remitente": remitente_norm,
            "texto": texto,
            "fecha": fecha,
            "media_id": media_id,
            "media_type": media_type_final,
        })
        if len(mensajes_panel[telefono]) > 150:
            mensajes_panel[telefono] = mensajes_panel[telefono][-150:]

        fila_cliente = _construir_fila_cliente_locked(telefono)

    if fila_cliente:
        encolar_tarea_supabase("upsert_cliente", fila_cliente)
        encolar_tarea_supabase("insert_mensaje", {
            "cuenta_id": CUENTA_ID,
            "telefono": telefono,
            "remitente": remitente_norm,
            "texto": texto or "",
            "fecha": fecha,
            "media_id": media_id or "",
            "media_type": media_type_final,
        })


# --- FUNCIONES DE WHATSAPP CLOUD API ---
def descargar_media_whatsapp(media_id):
    """Descarga bytes y MIME type desde Meta Cloud API usando el media_id."""
    if not WHATSAPP_TOKEN or not media_id:
        return None, None
    try:
        headers = {"Authorization": f"Bearer {WHATSAPP_TOKEN}"}
        meta_res = requests.get(
            f"https://graph.facebook.com/v21.0/{media_id}",
            headers=headers,
            timeout=(10, 15),
        )
        meta_res.raise_for_status()
        meta_data = meta_res.json()
        media_url = meta_data.get("url")
        mime_type = meta_data.get("mime_type", "application/octet-stream")
        if not media_url:
            return None, None

        file_res = requests.get(media_url, headers=headers, timeout=(10, 20))
        file_res.raise_for_status()
        return file_res.content, mime_type
    except Exception as e:
        log(f"[META MEDIA ERROR] ({media_id}): {e}")
        return None, None


def enviar_mensaje_whatsapp(telefono_destino, texto_mensaje):
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        log("[META ERROR] Falta WHATSAPP_TOKEN o PHONE_NUMBER_ID.")
        return False

    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": telefono_destino,
        "type": "text",
        "text": {"body": texto_mensaje},
    }

    try:
        respuesta = requests.post(url, headers=headers, json=payload, timeout=(10, 15))
        if respuesta.status_code >= 400:
            log(f"[META TEXTO ERROR] HTTP {respuesta.status_code}: {respuesta.text[:250]}")
            return False
        return True
    except requests.exceptions.RequestException as e:
        log(f"[META TEXTO EXCEPCION] {e}")
        return False


def enviar_multimedia_whatsapp(telefono_destino, tipo_media, url_archivo, nombre_archivo="", caption=""):
    if not WHATSAPP_TOKEN or not PHONE_NUMBER_ID:
        log("[META ERROR] Falta WHATSAPP_TOKEN o PHONE_NUMBER_ID.")
        return False

    url = f"https://graph.facebook.com/v21.0/{PHONE_NUMBER_ID}/messages"
    headers = {
        "Authorization": f"Bearer {WHATSAPP_TOKEN}",
        "Content-Type": "application/json",
    }

    tipo_lower = tipo_media.lower()

    payload = {
        "messaging_product": "whatsapp",
        "to": telefono_destino,
        "type": tipo_lower,
        tipo_lower: {"link": url_archivo},
    }

    if tipo_lower == "document" and nombre_archivo:
        payload[tipo_lower]["filename"] = nombre_archivo

    if caption and tipo_lower in ["video", "image", "document"]:
        payload[tipo_lower]["caption"] = caption

    try:
        respuesta = requests.post(url, headers=headers, json=payload, timeout=(10, 20))
        if respuesta.status_code >= 400:
            log(f"[META MEDIA ERROR] HTTP {respuesta.status_code}: {respuesta.text[:250]}")
            return False
        return True
    except requests.exceptions.RequestException as e:
        log(f"[META MEDIA EXCEPCION] {e}")
        return False


def enviar_respuesta_carla(numero_remitente, respuesta_final, activar_remarketing=True):
    """Envía texto y/o multimedia en orden a WhatsApp, registra en el panel y actualiza remarketing."""
    if esta_bot_pausado(numero_remitente):
        return

    try:
        patron_multimedia = r'\[(VIDEO|IMAGE|DOCUMENT|AUDIO):([^\]]+)\]'

        if re.search(patron_multimedia, respuesta_final, flags=re.IGNORECASE):
            partes = re.split(patron_multimedia, respuesta_final, flags=re.IGNORECASE)
            texto_inicial = partes[0].strip()

            bloques_media = []
            for idx in range(1, len(partes), 3):
                tipo_media = partes[idx].strip()
                url_archivo = partes[idx + 1].strip()
                texto_debajo = partes[idx + 2].strip() if (idx + 2) < len(partes) else ""
                bloques_media.append([tipo_media, url_archivo, texto_debajo])

            # Salvavidas 1: Si envía un solo archivo y puso el texto arriba dejando vacío abajo, lo une debajo del archivo
            if len(bloques_media) == 1 and texto_inicial and not bloques_media[0][2]:
                bloques_media[0][2] = texto_inicial
                texto_inicial = ""

            # Salvavidas 2: Si envía 2 archivos seguidos y dejó los párrafos juntos al final, los reparte en orden
            if len(bloques_media) >= 2 and not bloques_media[0][2] and bloques_media[-1][2]:
                parrafos_finales = [p.strip() for p in re.split(r'\n\s*\n', bloques_media[-1][2]) if p.strip()]
                if len(parrafos_finales) >= len(bloques_media):
                    for i in range(len(bloques_media) - 1):
                        bloques_media[i][2] = parrafos_finales[i]
                    bloques_media[-1][2] = "\n\n".join(parrafos_finales[len(bloques_media) - 1:])

            # 1. Si hay texto introductorio (como el puente en el Paso 2), lo envía primero en su burbuja
            if texto_inicial:
                enviar_mensaje_whatsapp(numero_remitente, texto_inicial)
                time.sleep(2.5)

            # 2. Envía cada archivo con su propio texto debajo y 4 segundos entre archivos para que Meta respete el orden
            total_archivos = len(bloques_media)
            for i, (tipo_media, url_archivo, caption_actual) in enumerate(bloques_media):
                nombre_archivo = url_archivo.split("/")[-1]
                es_ultimo = (i == total_archivos - 1)
                texto_post_media = ""

                # En Paso 3: separa el bloque final de Precio + Seguridad en su propia burbuja debajo de video-plataforma.mp4
                if es_ultimo and nombre_archivo.lower() == "video-plataforma.mp4" and caption_actual:
                    parrafos_video = [p.strip() for p in re.split(r'\n\s*\n', caption_actual) if p.strip()]
                    if len(parrafos_video) >= 2 and any(
                        k in "\n".join(parrafos_video[1:]).lower() for k in ("$30", "30 usd", "$60", "60 usd", "50% de descuento")
                    ):
                        caption_actual = parrafos_video[0]
                        texto_post_media = "\n\n".join(parrafos_video[1:])

                exito = enviar_multimedia_whatsapp(
                    numero_remitente,
                    tipo_media,
                    url_archivo,
                    nombre_archivo,
                    caption=caption_actual,
                )

                if not exito and caption_actual:
                    enviar_mensaje_whatsapp(numero_remitente, caption_actual)

                if texto_post_media:
                    # Pausa extra tras video-plataforma.mp4 para que Meta entregue el MP4 antes del bloque final de precio
                    time.sleep(8.0 if exito else 1.5)
                    enviar_mensaje_whatsapp(numero_remitente, texto_post_media)

                if not es_ultimo:
                    time.sleep(4.0)
        else:
            texto_limpio = respuesta_final.strip()
            if texto_limpio:
                enviar_mensaje_whatsapp(numero_remitente, texto_limpio)

        # Registrar respuesta de Carla en el Panel (RAM + Supabase)
        etapa_auto = "Link enviado" if "go.hotmart.com" in respuesta_final else None
        registrar_interaccion(
            telefono=numero_remitente,
            remitente="CARLA",
            texto=limpiar_etiquetas_para_panel(respuesta_final),
            tipo="text",
            forzar_etapa=etapa_auto,
        )

        # Programar o actualizar reloj de remarketing de 2 horas (solo tras precio/landing o link)
        if activar_remarketing:
            actualizar_y_programar_remarketing(numero_remitente, respuesta_final)
    except Exception:
        log(f"[ENVIO ERROR GENERAL] {traceback.format_exc()}")


# --- CEREBRO DE CARLA (PASOS 1-3 + LANDING GRATIS + NÚCLEO COMPACTO + 6 ANEXOS BAJO DEMANDA + VISIÓN Y AUDIO) ---
def procesar_mensaje_gemini(numero_remitente, texto_recibido, media_recibida=None):
    global historial_conversaciones

    if esta_bot_pausado(numero_remitente):
        return

    with semaforo:
        memoria = list(historial_conversaciones.get(numero_remitente, []))

    # --- 1. ATAJO GRATIS BLINDADO (PASOS 1 AL 3 + SALUDO LANDING SIN CONSUMIR TOKENS DE IA) ---
    paso_gratis, respuesta_gratis = detectar_paso_gratis(texto_recibido, media_recibida, memoria)
    if paso_gratis and respuesta_gratis:
        with semaforo:
            cli = clientes_panel.get(numero_remitente)
            if cli and cli.get("estado_bot") == "PAUSADO":
                return
            if paso_gratis == "LANDING":
                est = _obtener_estado_rmk_locked(numero_remitente)
                est["origen_landing"] = True
            memoria_actual = list(historial_conversaciones.get(numero_remitente, []))
            memoria_actual.append(f"Cliente: {texto_recibido}")
            memoria_actual.append(f"Tú: {compactar_para_historial(respuesta_gratis)}")
            historial_conversaciones[numero_remitente] = memoria_actual[-20:]

        log(f"[PASO {paso_gratis} GRATIS] {numero_remitente} | tokens=0")
        enviar_respuesta_carla(
            numero_remitente,
            respuesta_gratis,
            activar_remarketing=(paso_gratis != "LANDING"),
        )
        return

    # --- 2. CEREBRO GEMINI 3.5 FLASH-LITE (NÚCLEO ESTÁTICO EN systemInstruction + ANEXOS BAJO DEMANDA) ---
    hay_audio = bool(media_recibida and any(m.get("media_type") == "audio" for m in media_recibida))
    texto_sin_marcador_audio = re.sub(
        r"\[El cliente envió una nota de voz\]", "", texto_recibido or "", flags=re.IGNORECASE
    ).strip()
    es_solo_audio = hay_audio and not texto_sin_marcador_audio

    respuesta_fallback_audio = (
        "No pude escuchar bien tu nota de voz por un inconveniente de conexión 🙏. "
        "¿Podrías escribírmelo brevemente por texto para ayudarte de inmediato? 😊"
    )
    respuesta_final = respuesta_fallback_audio if es_solo_audio else "Lo siento, tengo un problema técnico temporal."
    gemini_ok = False

    if GEMINI_API_KEY:
        try:
            secciones = cargar_prompt_modular()
            instruccion_base = secciones["nucleo"]
            bloque_anexos, anexos_usados = seleccionar_anexos(
                numero_remitente, texto_recibido, media_recibida, secciones, memoria
            )

            texto_historial = ""
            if memoria:
                texto_historial = "Últimos mensajes de contexto:\n" + "\n".join(memoria)

            notas_adjuntos = []
            partes_adjuntas = []
            tiene_visual_adjunto = False
            tiene_audio_adjunto = False

            if media_recibida:
                for item in media_recibida[:2]:
                    contenido_bytes, mime_real = descargar_media_whatsapp(item.get("media_id"))
                    mime_usar = (mime_real or item.get("mime_type") or "").split(";")[0].strip().lower()
                    mime_usar = MIME_AUDIO_ALIAS.get(mime_usar, mime_usar)
                    if contenido_bytes and len(contenido_bytes) <= MAX_BYTES_GEMINI and mime_usar in MIME_SOPORTADOS_GEMINI:
                        b64 = base64.b64encode(contenido_bytes).decode("utf-8")
                        partes_adjuntas.append({
                            "inline_data": {
                                "mime_type": mime_usar,
                                "data": b64,
                            }
                        })
                        if mime_usar.startswith("audio/"):
                            tiene_audio_adjunto = True
                        else:
                            tiene_visual_adjunto = True
                    elif item.get("media_type") == "audio":
                        log(f"[AUDIO OMITIDO] {numero_remitente} | mime={mime_usar} | bytes={len(contenido_bytes) if contenido_bytes else 0}")

                if tiene_visual_adjunto:
                    notas_adjuntos.append(
                        "GUÍA INTERNA DE VISIÓN (NO IMPRIMIR NI CITAR): El prospecto adjuntó una imagen o documento PDF. "
                        "Obsérvalo con atención (puede ser un comprobante de pago con tarjeta, PayPal o medio local como Yape, un voucher o código pendiente o pagado como PagoEfectivo u otro comprobante, "
                        "una captura del checkout, del correo de Hotmart o un error en pantalla) y responde exactamente según lo que ves y tus reglas."
                    )

                if tiene_audio_adjunto:
                    notas_adjuntos.append(
                        "GUÍA INTERNA DE AUDIO (NO IMPRIMIR NI CITAR): El prospecto envió una nota de voz. "
                        "Escúchala con atención y responde directamente por texto a lo que preguntó o comentó, "
                        "siguiendo todas tus reglas de venta, embudo, pagos, post-pago y candados multimedia "
                        "(responde con naturalidad sin mencionar de forma robótica que escuchaste un audio, y no adjuntes archivos en Modo Landing, Post-Link o Post-Pago salvo que los pida explícitamente en su nota de voz)."
                    )

            # Si el cliente mandó solo nota de voz y no se pudo adjuntar el audio, no adivinar con Gemini
            if es_solo_audio and not tiene_audio_adjunto:
                log(f"[AUDIO FALLBACK] No se pudo procesar nota de voz de {numero_remitente}; pidiendo texto.")
                enviar_respuesta_carla(numero_remitente, respuesta_fallback_audio, activar_remarketing=False)
                return

            nota_caso_b = obtener_nota_etapa_caso_b(
                numero_remitente, memoria, media_recibida, texto_recibido
            )
            nota_caso_d, cierre_respaldo_caso_d = obtener_nota_rotacion_caso_d(
                numero_remitente, memoria, media_recibida, texto_recibido
            )
            nota_post_link = obtener_nota_post_link(
                numero_remitente, memoria, media_recibida, texto_recibido
            )

            secciones_usuario = []
            if bloque_anexos:
                secciones_usuario.append(bloque_anexos)
            if texto_historial:
                secciones_usuario.append(texto_historial)
            if notas_adjuntos:
                secciones_usuario.append("\n\n".join(notas_adjuntos))
            if nota_caso_b:
                secciones_usuario.append(nota_caso_b)
            elif nota_post_link:
                secciones_usuario.append(nota_post_link)
            elif nota_caso_d:
                secciones_usuario.append(nota_caso_d)
            secciones_usuario.append(f"Mensaje actual del prospecto: '{texto_recibido}'")
            prompt_usuario = "\n\n".join(secciones_usuario)

            res = llamar_gemini_api(
                instruccion_base,
                prompt_usuario,
                partes_adjuntas=partes_adjuntas,
                temperatura=0.4,
                permitir_fallback_texto=not es_solo_audio,
            )

            if res is not None and res.status_code == 200:
                data = res.json()
                usage = data.get("usageMetadata") or {}
                log(
                    f"[TOKENS {numero_remitente}] anexos={anexos_usados or ['ninguno']} | "
                    f"audio={tiene_audio_adjunto} | "
                    f"entrada={usage.get('promptTokenCount', 0)} | "
                    f"cache={usage.get('cachedContentTokenCount', 0)} | "
                    f"salida={usage.get('candidatesTokenCount', 0)}"
                )

                candidates = data.get("candidates") or []
                parts = (candidates[0].get("content", {}).get("parts") or []) if candidates else []
                texto_generado = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()

                if texto_generado:
                    with semaforo:
                        est_actual = estado_remarketing.get(numero_remitente, {})
                        es_landing_chat = bool(est_actual.get("origen_landing")) or es_mensaje_landing(
                            normalizar_texto(texto_recibido)
                        )
                        link_ya_enviado = bool(est_actual.get("link_enviado")) or any(
                            "go.hotmart.com" in item.lower() for item in memoria
                        )
                        pago_ya_confirmado = bool(est_actual.get("pago_confirmado"))

                    texto_normalizado = normalizar_etiquetas_multimedia(texto_generado)
                    texto_filtrado = filtrar_multimedia_no_solicitada(
                        texto_normalizado,
                        texto_recibido,
                        memoria,
                        es_landing_chat,
                        link_ya_enviado,
                        pago_ya_confirmado,
                        hay_audio=tiene_audio_adjunto,
                        bloquear_paso_3_prematuro=bool(nota_caso_b),
                    )
                    texto_sin_link_repetido = evitar_enlace_repetido(
                        texto_filtrado,
                        texto_recibido,
                        memoria,
                        hay_audio=tiene_audio_adjunto,
                    )
                    ya_saludo_antes = any(item.startswith("Tú:") for item in memoria)
                    respuesta_limpia = limpiar_formato_whatsapp(
                        texto_sin_link_repetido,
                        cierre_respaldo=cierre_respaldo_caso_d,
                        quitar_saludo_repetido=ya_saludo_antes,
                    )
                    if respuesta_limpia:
                        respuesta_final = respuesta_limpia
                        gemini_ok = True
                        # Salvavidas de video de bienvenida: SOLO en primer mensaje frío sin historial ni landing
                        if (
                            not memoria
                            and not es_landing_chat
                            and "video de arriba" in respuesta_final.lower()
                            and "[VIDEO:" not in respuesta_final.upper()
                        ):
                            respuesta_final = f"[VIDEO:{URL_VIDEO_GANCHO}]\n{respuesta_final}"
                            log(f"[SALVAVIDAS VIDEO] Etiqueta de video-gancho inyectada para {numero_remitente}")
                else:
                    log(f"[GEMINI AVISO] Respuesta vacía: {str(data)[:250]}")

                # Si pausaste a Carla justo mientras Gemini pensaba, no envía nada
                if esta_bot_pausado(numero_remitente):
                    return

                # --- INTERCEPTOR ANTI-DOBLE RESPUESTA (BLINDADO) ---
                with semaforo:
                    if numero_remitente in buzon_mensajes and buzon_mensajes[numero_remitente]:
                        buzon_mensajes[numero_remitente].insert(0, texto_recibido)
                        if media_recibida:
                            buzon_media.setdefault(numero_remitente, [])
                            buzon_media[numero_remitente] = media_recibida + buzon_media[numero_remitente]
                        if numero_remitente not in timers or not timers[numero_remitente].is_alive():
                            nuevo_timer = threading.Timer(
                                ESPERA_SEGUNDOS, despachar_buzon, args=[numero_remitente]
                            )
                            nuevo_timer.daemon = True
                            timers[numero_remitente] = nuevo_timer
                            nuevo_timer.start()
                        return

                    memoria_actual = list(historial_conversaciones.get(numero_remitente, []))
                    memoria_actual.append(f"Cliente: {texto_recibido}")
                    memoria_actual.append(f"Tú: {compactar_para_historial(respuesta_final)}")
                    historial_conversaciones[numero_remitente] = memoria_actual[-20:]
        except Exception:
            log(f"[GEMINI ERROR GENERAL] {traceback.format_exc()}")
    else:
        log("[GEMINI ERROR] GEMINI_API_KEY no configurada.")

    enviar_respuesta_carla(numero_remitente, respuesta_final, activar_remarketing=gemini_ok)


def despachar_buzon(numero_remitente):
    global buzon_mensajes, buzon_media, timers, candados_clientes

    with semaforo:
        if numero_remitente not in candados_clientes:
            candados_clientes[numero_remitente] = threading.Lock()
        candado_cliente = candados_clientes[numero_remitente]

    if not candado_cliente.acquire(timeout=45):
        log(f"[DESPACHAR ERROR] Timeout esperando candado para {numero_remitente}")
        return

    try:
        with semaforo:
            if numero_remitente in buzon_mensajes and buzon_mensajes[numero_remitente]:
                textos_agrupados = " ".join(buzon_mensajes[numero_remitente])
                media_agrupada = list(buzon_media.get(numero_remitente, []))

                del buzon_mensajes[numero_remitente]
                buzon_media.pop(numero_remitente, None)
                timers.pop(numero_remitente, None)
            else:
                return

        if esta_bot_pausado(numero_remitente):
            return

        procesar_mensaje_gemini(numero_remitente, textos_agrupados, media_agrupada)
    except Exception:
        log(f"[DESPACHAR EXCEPCION] {traceback.format_exc()}")
    finally:
        candado_cliente.release()


# --- RUTAS PRINCIPALES Y WEBHOOK ---
@app.route("/", methods=["GET"])
def home():
    verificar_keepalive_supabase()
    return "Servidor activo, conectado a WhatsApp, Gemini 3.5 Flash-Lite y Supabase (Arquitectura Modular Universal).", 200


@app.route("/webhook", methods=["GET", "POST"])
def webhook():
    global buzon_mensajes, buzon_media, timers, mensajes_procesados

    if request.method == "GET":
        mode = request.args.get("hub.mode")
        token = request.args.get("hub.verify_token")
        challenge = request.args.get("hub.challenge")

        if mode == "subscribe" and token == VERIFY_TOKEN:
            return challenge, 200
        else:
            return "Forbidden", 403

    elif request.method == "POST":
        try:
            body = request.get_json(silent=True) or {}

            if body.get("object") == "whatsapp_business_account":
                for entry in body.get("entry", []):
                    for change in entry.get("changes", []):
                        value = change.get("value", {})

                        if "statuses" in value:
                            continue

                        if "messages" in value:
                            contacts = value.get("contacts", [])
                            nombres_por_id = {
                                c.get("wa_id"): c.get("profile", {}).get("name", "")
                                for c in contacts
                                if isinstance(c, dict)
                            }
                            nombre_default = contacts[0].get("profile", {}).get("name", "") if contacts else ""

                            for mensaje in value["messages"]:
                                id_mensaje = mensaje.get("id")
                                numero_remitente = mensaje["from"]
                                tipo_msg = mensaje.get("type", "")
                                nombre_contacto = nombres_por_id.get(numero_remitente, nombre_default)

                                # Deduplicación segura para todos los tipos de mensaje
                                with semaforo:
                                    if id_mensaje:
                                        if id_mensaje in mensajes_procesados:
                                            continue
                                        mensajes_procesados.add(id_mensaje)
                                        if len(mensajes_procesados) > 1000:
                                            mensajes_procesados.clear()

                                texto_para_bot = None
                                texto_para_panel = ""
                                media_info = None
                                tipo_panel = "text"
                                media_id = ""

                                if tipo_msg == "text":
                                    texto_recibido = mensaje["text"]["body"]
                                    texto_para_bot = texto_recibido
                                    texto_para_panel = texto_recibido
                                    tipo_panel = "text"

                                elif tipo_msg == "image":
                                    img_obj = mensaje.get("image", {})
                                    media_id = img_obj.get("id", "")
                                    mime_type = img_obj.get("mime_type", "image/jpeg")
                                    caption = img_obj.get("caption", "").strip()
                                    tipo_panel = "image"
                                    texto_para_panel = caption if caption else "[Imagen enviada]"
                                    texto_para_bot = caption if caption else "[El cliente envió una imagen]"
                                    if media_id:
                                        media_info = {
                                            "media_id": media_id,
                                            "media_type": "image",
                                            "mime_type": mime_type,
                                        }

                                elif tipo_msg == "document":
                                    doc_obj = mensaje.get("document", {})
                                    media_id = doc_obj.get("id", "")
                                    mime_type = doc_obj.get("mime_type", "application/pdf")
                                    filename = doc_obj.get("filename", "documento")
                                    caption = doc_obj.get("caption", "").strip()
                                    tipo_panel = "document"
                                    texto_para_panel = caption if caption else f"[Documento: {filename}]"
                                    texto_para_bot = (
                                        f"[El cliente envió un documento: {filename}] {caption}".strip()
                                        if caption
                                        else f"[El cliente envió un documento: {filename}]"
                                    )
                                    if media_id:
                                        media_info = {
                                            "media_id": media_id,
                                            "media_type": "document",
                                            "mime_type": mime_type,
                                            "filename": filename,
                                        }

                                elif tipo_msg == "audio":
                                    aud_obj = mensaje.get("audio", {})
                                    media_id = aud_obj.get("id", "")
                                    mime_type = aud_obj.get("mime_type", "audio/ogg")
                                    tipo_panel = "audio"
                                    texto_para_panel = "[Nota de voz recibida]"
                                    texto_para_bot = "[El cliente envió una nota de voz]"
                                    if media_id:
                                        media_info = {
                                            "media_id": media_id,
                                            "media_type": "audio",
                                            "mime_type": mime_type,
                                        }

                                elif tipo_msg in ("video", "sticker"):
                                    registrar_actividad_cliente_rmk(numero_remitente, "")
                                    registrar_interaccion(
                                        telefono=numero_remitente,
                                        remitente="CLIENTE",
                                        texto=f"[{tipo_msg.capitalize()} recibido]",
                                        tipo=tipo_msg,
                                        nombre=nombre_contacto,
                                    )
                                    continue
                                else:
                                    continue

                                # 0. Cancelar al instante cualquier reloj de remarketing pendiente
                                registrar_actividad_cliente_rmk(numero_remitente, texto_para_bot or "")

                                # 1. Registrar siempre en el panel (RAM + Supabase)
                                registrar_interaccion(
                                    telefono=numero_remitente,
                                    remitente="CLIENTE",
                                    texto=texto_para_panel,
                                    tipo=tipo_panel,
                                    media_id=media_id,
                                    nombre=nombre_contacto,
                                )

                                # 2. Si Carla está pausada manualmente en este chat, no programa respuesta
                                if esta_bot_pausado(numero_remitente):
                                    continue

                                # 3. Agrupar en el buzón con tu temporizador original de 5 segundos
                                if texto_para_bot:
                                    with semaforo:
                                        if numero_remitente not in buzon_mensajes:
                                            buzon_mensajes[numero_remitente] = []
                                        buzon_mensajes[numero_remitente].append(texto_para_bot)

                                        if media_info:
                                            if numero_remitente not in buzon_media:
                                                buzon_media[numero_remitente] = []
                                            buzon_media[numero_remitente].append(media_info)

                                        if numero_remitente in timers:
                                            timers[numero_remitente].cancel()

                                        nuevo_timer = threading.Timer(
                                            ESPERA_SEGUNDOS, despachar_buzon, args=[numero_remitente]
                                        )
                                        nuevo_timer.daemon = True
                                        timers[numero_remitente] = nuevo_timer
                                        nuevo_timer.start()

        except Exception:
            log(f"[WEBHOOK EXCEPCION] {traceback.format_exc()}")

        return jsonify({"status": "success"}), 200


# --- RUTAS PRIVADAS DE LA MINI WEB (/panel) ---
def requiere_panel_auth(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("panel_auth"):
            return jsonify({"ok": False, "error": "No autorizado"}), 401
        return fn(*args, **kwargs)
    return wrapper


@app.route("/panel", methods=["GET"])
def panel_view():
    return render_template("panel.html")


@app.route("/api/login", methods=["POST"])
def api_login():
    if not PANEL_PASSWORD:
        return jsonify({"ok": False, "error": "Falta configurar PANEL_PASSWORD en Render."}), 401
    data = request.get_json(silent=True) or {}
    pwd = str(data.get("password", "")).strip()
    if secrets.compare_digest(pwd, PANEL_PASSWORD):
        session["panel_auth"] = True
        return jsonify({"ok": True}), 200
    return jsonify({"ok": False, "error": "Contraseña incorrecta."}), 401


@app.route("/api/logout", methods=["POST"])
def api_logout():
    session.clear()
    return jsonify({"ok": True}), 200


@app.route("/api/chats", methods=["GET"])
@requiere_panel_auth
def api_chats():
    with semaforo:
        lista = sorted(
            clientes_panel.values(),
            key=lambda c: c.get("_orden", 0),
            reverse=True,
        )
        chats_limpios = [
            {
                "telefono": c["telefono"],
                "nombre": c["nombre"],
                "estado_bot": c["estado_bot"],
                "etapa": c["etapa"],
                "ultimo_mensaje": c["ultimo_mensaje"],
                "ultima_fecha": c["ultima_fecha"],
                "notas": c["notas"],
                "no_leidos": c.get("no_leidos", 0),
            }
            for c in lista
        ]
    return jsonify({"ok": True, "chats": chats_limpios}), 200


@app.route("/api/chat/<telefono>", methods=["GET"])
@requiere_panel_auth
def api_chat_detalle(telefono):
    habia_no_leidos = False
    with semaforo:
        cli = clientes_panel.get(telefono)
        if not cli:
            return jsonify({"ok": False, "error": "Cliente no encontrado"}), 404
        if cli.get("no_leidos", 0) > 0:
            cli["no_leidos"] = 0
            habia_no_leidos = True
        cliente_out = {
            "telefono": cli["telefono"],
            "nombre": cli["nombre"],
            "estado_bot": cli["estado_bot"],
            "etapa": cli["etapa"],
            "ultimo_mensaje": cli["ultimo_mensaje"],
            "ultima_fecha": cli["ultima_fecha"],
            "notas": cli["notas"],
        }
        msgs_out = list(mensajes_panel.get(telefono, []))
    if habia_no_leidos:
        programar_guardado_cliente(telefono)
    return jsonify({"ok": True, "cliente": cliente_out, "mensajes": msgs_out}), 200


@app.route("/api/toggle_bot", methods=["POST"])
@requiere_panel_auth
def api_toggle_bot():
    data = request.get_json(silent=True) or {}
    telefono = str(data.get("telefono", "")).strip()
    nuevo_estado = str(data.get("estado_bot", "ACTIVO")).strip().upper()
    if nuevo_estado not in ("ACTIVO", "PAUSADO"):
        return jsonify({"ok": False, "error": "Estado inválido"}), 400

    with semaforo:
        cli = clientes_panel.get(telefono)
        if not cli:
            return jsonify({"ok": False, "error": "Cliente no encontrado"}), 404
        cli["estado_bot"] = nuevo_estado
        if nuevo_estado == "PAUSADO":
            if telefono in timers:
                timers[telefono].cancel()
                del timers[telefono]
            _cancelar_timer_remarketing_locked(telefono)
            buzon_mensajes.pop(telefono, None)
            buzon_media.pop(telefono, None)

    programar_guardado_cliente(telefono)
    return jsonify({"ok": True, "estado_bot": nuevo_estado}), 200


@app.route("/api/update_client", methods=["POST"])
@requiere_panel_auth
def api_update_client():
    data = request.get_json(silent=True) or {}
    telefono = str(data.get("telefono", "")).strip()
    etapa = str(data.get("etapa", "Nuevo")).strip()
    notas = str(data.get("notas", "")).strip()

    with semaforo:
        cli = clientes_panel.get(telefono)
        if not cli:
            return jsonify({"ok": False, "error": "Cliente no encontrado"}), 404
        cli["etapa"] = etapa
        cli["notas"] = notas

        etapa_low = etapa.lower()
        if any(k in etapa_low for k in ("pagado", "venta", "compr", "cerrado", "alumn")):
            _cancelar_timer_remarketing_locked(telefono)
            est = _obtener_estado_rmk_locked(telefono)
            est["pago_confirmado"] = True

    programar_guardado_cliente(telefono)
    return jsonify({"ok": True}), 200


@app.route("/api/reset_chat", methods=["POST"])
@requiere_panel_auth
def api_reset_chat():
    """Borra solo el historial de un contacto específico (en RAM y Supabase) para pruebas limpias."""
    data = request.get_json(silent=True) or {}
    telefono = str(data.get("telefono", "")).strip()
    if not telefono:
        return jsonify({"ok": False, "error": "Falta teléfono"}), 400

    with semaforo:
        if telefono in timers:
            timers[telefono].cancel()
            del timers[telefono]
        _cancelar_timer_remarketing_locked(telefono)
        buzon_mensajes.pop(telefono, None)
        buzon_media.pop(telefono, None)
        historial_conversaciones.pop(telefono, None)
        estado_remarketing.pop(telefono, None)
        clientes_panel.pop(telefono, None)
        mensajes_panel.pop(telefono, None)

    encolar_tarea_supabase("delete_cliente", {"telefono": telefono}, esperar=True)
    log(f"[RESET CHAT] Historial reiniciado para {telefono}")
    return jsonify({"ok": True}), 200


@app.route("/api/send", methods=["POST"])
@requiere_panel_auth
def api_send_manual():
    data = request.get_json(silent=True) or {}
    telefono = str(data.get("telefono", "")).strip()
    texto = str(data.get("texto", "")).strip()
    if not telefono or not texto:
        return jsonify({"ok": False, "error": "Falta teléfono o mensaje"}), 400

    exito = enviar_mensaje_whatsapp(telefono, texto)
    if not exito:
        return jsonify({
            "ok": False,
            "error": "Meta no permitió el envío (verifica si pasaron más de 24h desde el último mensaje del cliente).",
        }), 400

    # Al intervenir tú manualmente, Carla se pausa en este chat, cancela remarketing y guarda tu mensaje en memoria
    with semaforo:
        cli = clientes_panel.get(telefono)
        if cli:
            cli["estado_bot"] = "PAUSADO"
        if telefono in timers:
            timers[telefono].cancel()
            del timers[telefono]
        _cancelar_timer_remarketing_locked(telefono)
        buzon_mensajes.pop(telefono, None)
        buzon_media.pop(telefono, None)

        memoria_actual = list(historial_conversaciones.get(telefono, []))
        memoria_actual.append(f"Tú: {texto}")
        historial_conversaciones[telefono] = memoria_actual[-20:]

    registrar_interaccion(
        telefono=telefono,
        remitente="HUMANO",
        texto=texto,
        tipo="text",
    )
    return jsonify({"ok": True}), 200


@app.route("/api/media/<media_id>", methods=["GET"])
@requiere_panel_auth
def api_media(media_id):
    contenido, mime_type = descargar_media_whatsapp(media_id)
    if not contenido:
        return "Archivo no disponible o expirado en Meta.", 404
    return Response(contenido, mimetype=mime_type or "application/octet-stream")


# Inicializar conexión y carga desde Supabase al arrancar el servidor (Gunicorn o local)
inicializar_supabase()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
