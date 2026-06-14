import os
import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    filters,
    ContextTypes,
)
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
import pytz

# ─── Configuración ────────────────────────────────────────────────────────────
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")          # Token de @BotFather
ADMIN_CHAT_ID = int(os.environ.get("ADMIN_CHAT_ID", "0"))  # Tu chat ID
TIMEZONE = os.environ.get("TIMEZONE", "America/Sao_Paulo")  # Zona horaria

RESERVAS_FILE = Path("reservas.json")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

# ─── Meses en español ─────────────────────────────────────────────────────────
MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}

# ─── Persistencia ─────────────────────────────────────────────────────────────
def cargar_reservas() -> list:
    if RESERVAS_FILE.exists():
        with open(RESERVAS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def guardar_reservas(reservas: list):
    with open(RESERVAS_FILE, "w", encoding="utf-8") as f:
        json.dump(reservas, f, ensure_ascii=False, indent=2)


# ─── Parser de reservas ───────────────────────────────────────────────────────
def parse_reserva(texto: str) -> dict | None:
    """
    Extrae los campos de una reserva en el formato especificado.
    Devuelve un dict con los datos o None si el texto no parece una reserva.
    """
    campos = {
        "tour": r"Tour:\s*(.+)",
        "fecha_texto": r"Fecha:\s*(.+)",
        "nombre": r"Nombre completo persona que reserva:\s*(.+)",
        "contacto": r"Contacto persona que reserva:\s*(.+)",
        "nacionalidad": r"Nacionalidad:\s*(.+)",
        "idioma": r"Idioma:\s*(.+)",
        "punto_recogida": r"Punto de recogida:\s*(.+)",
        "nro_personas": r"Nro de personas:\s*(.+)",
        "valor_unitario": r"Valor unitario:\s*(.+)",
        "valor_total": r"Valor total:\s*(.+)",
        "metodo_pago": r"Método de pago:\s*(.+)|Metodo de pago:\s*(.+)",
    }

    resultado = {}
    for campo, patron in campos.items():
        match = re.search(patron, texto, re.IGNORECASE)
        if match:
            # captura el primer grupo no nulo
            valor = next((g for g in match.groups() if g is not None), "").strip()
            resultado[campo] = valor

    # Necesitamos al menos tour + fecha + nombre para considerar que es una reserva
    if not all(k in resultado for k in ("tour", "fecha_texto", "nombre")):
        return None

    # Parsear la fecha ("22 de Junio", "5 de enero", etc.)
    resultado["fecha_iso"] = parsear_fecha(resultado.get("fecha_texto", ""))
    resultado["texto_original"] = texto.strip()
    resultado["registrado_en"] = datetime.now().isoformat()

    return resultado


def parsear_fecha(fecha_texto: str) -> str | None:
    """
    Convierte '22 de Junio' → '2026-06-22'.
    Si no puede parsear, devuelve None.
    """
    fecha_texto = fecha_texto.strip().lower()
    match = re.search(r"(\d{1,2})\s+de\s+(\w+)(?:\s+(?:de\s+)?(\d{4}))?", fecha_texto)
    if not match:
        return None

    dia = int(match.group(1))
    mes_nombre = match.group(2)
    anio_str = match.group(3)

    mes = MESES.get(mes_nombre)
    if not mes:
        return None

    tz = pytz.timezone(TIMEZONE)
    hoy = datetime.now(tz)
    anio = int(anio_str) if anio_str else hoy.year

    # Si la fecha ya pasó este año, asumimos el año siguiente
    try:
        fecha = datetime(anio, mes, dia)
        if not anio_str and fecha.date() < hoy.date():
            fecha = fecha.replace(year=anio + 1)
        return fecha.strftime("%Y-%m-%d")
    except ValueError:
        return None


# ─── Handlers ─────────────────────────────────────────────────────────────────
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 ¡Hola! Soy tu bot de reservas.\n\n"
        "Envíame una reserva en el formato establecido y la guardaré automáticamente. "
        "Recibirás un recordatorio el día anterior a las 12:00 del mediodía.\n\n"
        "Comandos disponibles:\n"
        "/listar — Ver todas las reservas activas\n"
        "/eliminar [id] — Eliminar una reserva por su ID"
    )


async def listar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != ADMIN_CHAT_ID:
        return

    reservas = cargar_reservas()
    tz = pytz.timezone(TIMEZONE)
    hoy = datetime.now(tz).date()

    activas = [r for r in reservas if r.get("fecha_iso") and r["fecha_iso"] >= str(hoy)]
    activas.sort(key=lambda r: r["fecha_iso"])

    if not activas:
        await update.message.reply_text("No hay reservas activas.")
        return

    texto = f"📋 *{len(activas)} reserva(s) activa(s):*\n\n"
    for i, r in enumerate(activas, 1):
        texto += (
            f"*#{i} — ID: `{r['id']}`*\n"
            f"📅 {r.get('fecha_texto', '')} | 🎒 {r.get('tour', '')}\n"
            f"👤 {r.get('nombre', '')} | 👥 {r.get('nro_personas', '')} personas\n\n"
        )

    await update.message.reply_text(texto, parse_mode="Markdown")


async def eliminar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.id != ADMIN_CHAT_ID:
        return

    if not context.args:
        await update.message.reply_text("Uso: /eliminar [id]")
        return

    reserva_id = context.args[0]
    reservas = cargar_reservas()
    nuevas = [r for r in reservas if r.get("id") != reserva_id]

    if len(nuevas) == len(reservas):
        await update.message.reply_text(f"No encontré ninguna reserva con ID `{reserva_id}`.", parse_mode="Markdown")
        return

    guardar_reservas(nuevas)
    await update.message.reply_text(f"✅ Reserva `{reserva_id}` eliminada.", parse_mode="Markdown")


async def recibir_mensaje(update: Update, context: ContextTypes.DEFAULT_TYPE):
    texto = update.message.text or ""
    reserva = parse_reserva(texto)

    if reserva is None:
        # No es una reserva, ignorar mensajes que no son del admin
        if update.effective_chat.id == ADMIN_CHAT_ID:
            await update.message.reply_text(
                "❓ No reconocí el formato de reserva. Asegúrate de incluir al menos:\n"
                "Tour, Fecha y Nombre completo."
            )
        return

    # Generar ID único simple
    reservas = cargar_reservas()
    reserva["id"] = f"R{len(reservas) + 1:04d}"

    reservas.append(reserva)
    guardar_reservas(reservas)

    fecha_display = reserva.get("fecha_texto", reserva.get("fecha_iso", "desconocida"))
    respuesta = (
        f"✅ *Reserva guardada correctamente*\n\n"
        f"🆔 ID: `{reserva['id']}`\n"
        f"🎒 Tour: {reserva.get('tour', '-')}\n"
        f"📅 Fecha: {fecha_display}\n"
        f"👤 {reserva.get('nombre', '-')}\n"
        f"👥 {reserva.get('nro_personas', '-')} persona(s)\n"
        f"💰 Total: {reserva.get('valor_total', '-')}\n\n"
        f"🔔 Recibirás un recordatorio el día anterior a las 12:00."
    )

    await update.message.reply_text(respuesta, parse_mode="Markdown")


# ─── Recordatorios ────────────────────────────────────────────────────────────
async def enviar_recordatorios(app: Application):
    """Se ejecuta todos los días a las 12:00. Busca reservas para mañana."""
    tz = pytz.timezone(TIMEZONE)
    manana = (datetime.now(tz) + timedelta(days=1)).strftime("%Y-%m-%d")

    reservas = cargar_reservas()
    for r in reservas:
        if r.get("fecha_iso") == manana:
            mensaje = (
                f"🔔 *Recordatorio: tienes una reserva mañana*\n\n"
                f"{r['texto_original']}"
            )
            try:
                await app.bot.send_message(
                    chat_id=ADMIN_CHAT_ID,
                    text=mensaje,
                    parse_mode="Markdown",
                )
                logger.info(f"Recordatorio enviado para reserva {r['id']}")
            except Exception as e:
                logger.error(f"Error enviando recordatorio: {e}")


# ─── Main ─────────────────────────────────────────────────────────────────────
def main():
    if not BOT_TOKEN:
        raise ValueError("Falta BOT_TOKEN en las variables de entorno")
    if not ADMIN_CHAT_ID:
        raise ValueError("Falta ADMIN_CHAT_ID en las variables de entorno")

    app = Application.builder().token(BOT_TOKEN).build()

    # Handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("listar", listar))
    app.add_handler(CommandHandler("eliminar", eliminar))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, recibir_mensaje))

    # Scheduler para recordatorios diarios a las 12:00
    tz = pytz.timezone(TIMEZONE)
    scheduler = AsyncIOScheduler(timezone=tz)
    scheduler.add_job(
        enviar_recordatorios,
        CronTrigger(hour=12, minute=0, timezone=tz),
        args=[app],
    )
    scheduler.start()
    logger.info(f"Scheduler iniciado — recordatorios a las 12:00 ({TIMEZONE})")

    logger.info("Bot iniciado...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
