import os
import re
from datetime import datetime, timezone

from telegram import Update, ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
)

import gspread
from google.oauth2.service_account import Credentials

# --- Stati conversazione ---
NOME, COGNOME, TELEFONO, PRESENZA, MANGIA, BEVE = range(6)

# --- Google Sheets setup ---
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]
SERVICE_JSON_PATH = "service_account.json"

SHEET_NAME = os.getenv("SHEET_NAME", "Pasquetta - Registrazioni")
SHEET_TAB = os.getenv("SHEET_TAB", "Foglio1")

# --- Timeout (10 minuti) ---
TIMEOUT_SECONDS = 10 * 60
TIMEOUT_JOB_KEY = "timeout_job"

YESNO_KB = ReplyKeyboardMarkup([["Sì", "No"]], resize_keyboard=True, one_time_keyboard=True)


def get_worksheet():
    creds = Credentials.from_service_account_file(SERVICE_JSON_PATH, scopes=SCOPES)
    gc = gspread.authorize(creds)
    sh = gc.open(SHEET_NAME)
    return sh.worksheet(SHEET_TAB)


def normalize_yesno(text: str):
    t = (text or "").strip().lower()
    if t in {"si", "sì", "s"}:
        return "Sì"
    if t in {"no", "n"}:
        return "No"
    return None


def valid_phone(text: str):
    # accetta numeri con spazi/+/- (poi valida che siano 8-15 cifre)
    raw = (text or "").strip()
    digits = re.sub(r"\D", "", raw)
    if 8 <= len(digits) <= 15:
        return raw
    return None


async def _timeout_job(context: ContextTypes.DEFAULT_TYPE):
    # chiamata dopo 10 minuti di inattività
    job = context.job
    chat_id = job.chat_id
    user_id = job.data.get("user_id")

    # segna timeout e pulisci dati raccolti
    if "users" not in context.application.chat_data[chat_id]:
        context.application.chat_data[chat_id]["users"] = {}
    context.application.chat_data[chat_id]["users"][user_id] = {"timed_out": True}

    await context.bot.send_message(
        chat_id=chat_id,
        text="⏰ Sono passati 10 minuti. Riscrivimi /iscrivi per ricominciare da capo.",
        reply_markup=ReplyKeyboardRemove(),
    )


def _schedule_timeout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # cancella eventuale job precedente e ne pianifica uno nuovo
    job = context.user_data.get(TIMEOUT_JOB_KEY)
    if job:
        job.schedule_removal()

    chat_id = update.effective_chat.id
    user_id = update.effective_user.id

    new_job = context.job_queue.run_once(
        _timeout_job,
        when=TIMEOUT_SECONDS,
        chat_id=chat_id,
        data={"user_id": user_id},
        name=f"timeout_{chat_id}_{user_id}",
    )
    context.user_data[TIMEOUT_JOB_KEY] = new_job


def _cancel_timeout(context: ContextTypes.DEFAULT_TYPE):
    job = context.user_data.get(TIMEOUT_JOB_KEY)
    if job:
        job.schedule_removal()
    context.user_data.pop(TIMEOUT_JOB_KEY, None)


def _is_timed_out(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    users = context.application.chat_data.get(chat_id, {}).get("users", {})
    return users.get(user_id, {}).get("timed_out", False)


def _clear_timeout_flag(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user_id = update.effective_user.id
    if chat_id in context.application.chat_data and "users" in context.application.chat_data[chat_id]:
        context.application.chat_data[chat_id]["users"].pop(user_id, None)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Ciao! Per compilare l’iscrizione scrivi /iscrivi")


async def iscrivi(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # reset
    _clear_timeout_flag(update, context)
    context.user_data.clear()

    _schedule_timeout(update, context)
    await update.message.reply_text("Iniziamo. Dimmi il tuo NOME:")
    return NOME


async def nome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if _is_timed_out(update, context):
        await update.message.reply_text("⏰ Sessione scaduta. Scrivi /iscrivi per ricominciare.")
        return ConversationHandler.END

    _schedule_timeout(update, context)
    text = (update.message.text or "").strip()
    if len(text) < 2:
        await update.message.reply_text("Nome non valido. Riscrivilo (es. Marco):")
        return NOME

    context.user_data["nome"] = text
    await update.message.reply_text("Ora il COGNOME:")
    return COGNOME


async def cognome(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if _is_timed_out(update, context):
        await update.message.reply_text("⏰ Sessione scaduta. Scrivi /iscrivi per ricominciare.")
        return ConversationHandler.END

    _schedule_timeout(update, context)
    text = (update.message.text or "").strip()
    if len(text) < 2:
        await update.message.reply_text("Cognome non valido. Riscrivilo (es. Rossi):")
        return COGNOME

    context.user_data["cognome"] = text
    await update.message.reply_text("Numero di cellulare (solo numero, va bene anche con +39):")
    return TELEFONO


async def telefono(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if _is_timed_out(update, context):
        await update.message.reply_text("⏰ Sessione scaduta. Scrivi /iscrivi per ricominciare.")
        return ConversationHandler.END

    _schedule_timeout(update, context)
    phone = valid_phone(update.message.text)
    if not phone:
        await update.message.reply_text("Numero non valido. Riprova (es. +39 3331234567):")
        return TELEFONO

    context.user_data["telefono"] = phone
    await update.message.reply_text("Sei presente a Pasquetta? (Sì/No)", reply_markup=YESNO_KB)
    return PRESENZA


async def presenza(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if _is_timed_out(update, context):
        await update.message.reply_text("⏰ Sessione scaduta. Scrivi /iscrivi per ricominciare.")
        return ConversationHandler.END

    _schedule_timeout(update, context)
    yn = normalize_yesno(update.message.text)
    if yn is None:
        await update.message.reply_text("Rispondi solo con Sì o No.", reply_markup=YESNO_KB)
        return PRESENZA

    context.user_data["presenza"] = yn
    await update.message.reply_text("Mangi? (Sì/No)", reply_markup=YESNO_KB)
    return MANGIA


async def mangia(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if _is_timed_out(update, context):
        await update.message.reply_text("⏰ Sessione scaduta. Scrivi /iscrivi per ricominciare.")
        return ConversationHandler.END

    _schedule_timeout(update, context)
    yn = normalize_yesno(update.message.text)
    if yn is None:
        await update.message.reply_text("Rispondi solo con Sì o No.", reply_markup=YESNO_KB)
        return MANGIA

    context.user_data["mangia"] = yn
    await update.message.reply_text("Bevi? (Sì/No)", reply_markup=YESNO_KB)
    return BEVE


async def beve(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if _is_timed_out(update, context):
        await update.message.reply_text("⏰ Sessione scaduta. Scrivi /iscrivi per ricominciare.")
        return ConversationHandler.END

    # ultimo step: se risponde bene, SALVIAMO
    yn = normalize_yesno(update.message.text)
    if yn is None:
        _schedule_timeout(update, context)
        await update.message.reply_text("Rispondi solo con Sì o No.", reply_markup=YESNO_KB)
        return BEVE

    context.user_data["beve"] = yn

    # stop timeout: stiamo per salvare
    _cancel_timeout(context)

    user = update.effective_user
    username = user.username or ""
    timestamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

    row = [
        timestamp,
        context.user_data.get("nome", ""),
        context.user_data.get("cognome", ""),
        context.user_data.get("telefono", ""),
        context.user_data.get("presenza", ""),
        context.user_data.get("mangia", ""),
        context.user_data.get("beve", ""),
        username,
    ]

    ws = get_worksheet()
    ws.append_row(row, value_input_option="USER_ENTERED")

    await update.message.reply_text("✅ Compilazione completata e salvata!", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END


async def annulla(update: Update, context: ContextTypes.DEFAULT_TYPE):
    _cancel_timeout(context)
    context.user_data.clear()
    await update.message.reply_text("Operazione annullata. Scrivi /iscrivi per ricominciare.", reply_markup=ReplyKeyboardRemove())
    return ConversationHandler.END


def main():
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Manca BOT_TOKEN come variabile ambiente.")

    app = Application.builder().token(token).build()

    conv = ConversationHandler(
        entry_points=[CommandHandler("iscrivi", iscrivi)],
        states={
            NOME: [MessageHandler(filters.TEXT & ~filters.COMMAND, nome)],
            COGNOME: [MessageHandler(filters.TEXT & ~filters.COMMAND, cognome)],
            TELEFONO: [MessageHandler(filters.TEXT & ~filters.COMMAND, telefono)],
            PRESENZA: [MessageHandler(filters.TEXT & ~filters.COMMAND, presenza)],
            MANGIA: [MessageHandler(filters.TEXT & ~filters.COMMAND, mangia)],
            BEVE: [MessageHandler(filters.TEXT & ~filters.COMMAND, beve)],
        },
        fallbacks=[CommandHandler("annulla", annulla), CommandHandler("iscrivi", iscrivi)],
        allow_reentry=True,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(conv)

    app.run_polling()


if __name__ == "__main__":
    main()