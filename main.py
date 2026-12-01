
import os
import json
import base64
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, Request, Header, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from telegram import (
    Update,
    ReplyKeyboardMarkup,
    KeyboardButton,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from database import init_db, engine
from companies import router as companies_router
from login import router as auth_router
from employees import router as employees_router
from projects import router as projects_router

from bot import start, help_command, menu_handler

# Attendance API router (added for AttendPro attendance integration)
try:
    from attendance_api import router as attendance_router
    ATTENDANCE_API_AVAILABLE = True
except ImportError:
    attendance_router = None
    ATTENDANCE_API_AVAILABLE = False


# --------------------------------------------------
# LOGGING
# --------------------------------------------------

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)

logger = logging.getLogger("AttendPro")


# --------------------------------------------------
# ENVIRONMENT VARIABLES
# --------------------------------------------------

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "").rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")

telegram_app = None


# --------------------------------------------------
# SIGNATURE CONFIRMATION KEYBOARD
# --------------------------------------------------

SIGNATURE_CONFIRM_MENU = ReplyKeyboardMarkup(
    [
        [KeyboardButton("🖊️ ፊርማዬን አረጋግጥ")],
        [KeyboardButton("❌ ሰርዝ")],
    ],
    resize_keyboard=True,
)


# --------------------------------------------------
# GPS LOCATION HANDLER
# --------------------------------------------------

async def gps_location_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Receive and temporarily store Telegram GPS coordinates."""

    message = update.effective_message
    user = update.effective_user

    if not message or not user or not message.location:
        return

    location = message.location

    context.user_data["attendpro_gps"] = {
        "telegram_user_id": user.id,
        "latitude": location.latitude,
        "longitude": location.longitude,
        "gps_accuracy": getattr(location, "horizontal_accuracy", None),
        "received_at": datetime.now(timezone.utc).isoformat(),
    }

    logger.info(
        "GPS location received from Telegram user ID %s",
        user.id,
    )

    await message.reply_text(
        "📍 GPS አካባቢዎ ተቀብሏል።\n\n"
        "Latitude: {:.6f}\n"
        "Longitude: {:.6f}\n\n"
        "ይህ መረጃ ለAttendance ማረጋገጫ "
        "ይጠቅማል።".format(
            location.latitude,
            location.longitude,
        )
    )


# --------------------------------------------------
# SIGNATURE WEB APP DATA HANDLER
# --------------------------------------------------

async def signature_webapp_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Receive signature data sent by Telegram Mini App."""

    message = update.effective_message
    user = update.effective_user

    if not message or not user or not message.web_app_data:
        return

    try:
        raw_data = message.web_app_data.data
        payload = json.loads(raw_data)

        if not isinstance(payload, dict):
            raise ValueError("Invalid payload format")

        if payload.get("type") != "attendpro_signature":
            raise ValueError("Unknown WebApp payload type")

        signature_data = payload.get("signature_data")

        if not isinstance(signature_data, str):
            raise ValueError("Signature data missing")

        prefix = "data:image/png;base64,"

        if not signature_data.startswith(prefix):
            raise ValueError("Invalid signature image format")

        encoded_image = signature_data[len(prefix):]

        if len(encoded_image) > 500_000:
            raise ValueError("Signature image is too large")

        decoded_image = base64.b64decode(
            encoded_image,
            validate=True,
        )

        if not decoded_image:
            raise ValueError("Empty signature image")

        # Verify PNG file signature bytes
        png_magic = b"\x89PNG\r\n\x1a\n"

        if not decoded_image.startswith(png_magic):
            raise ValueError("Invalid PNG file")

        context.user_data["attendpro_signature"] = {
            "signature_data": signature_data,
            "telegram_user_id": user.id,
            "received_at": datetime.now(
                timezone.utc
            ).isoformat(),
        }

        # Signature is received but not yet confirmed by the user
        context.user_data["attendpro_signature_confirmed"] = False

        logger.info(
            "Signature received from Telegram user ID %s",
            user.id,
        )

        await message.reply_text(
            "✅ ፊርማዎ ተቀብሏል።\n\n"
            "ከAttendance ሂደቱ ጋር ለማያያዝ "
            "ከታች ያለውን የማረጋገጫ ቁልፍ ይጫኑ።",
            reply_markup=SIGNATURE_CONFIRM_MENU,
        )

    except (
        json.JSONDecodeError,
        ValueError,
        TypeError,
    ) as exc:
        logger.warning(
            "Invalid signature data from Telegram user %s: %s",
            user.id if user else "unknown",
            exc,
        )

        await message.reply_text(
            "❌ የፊርማ ዳታው ትክክል አይደለም። "
            "እባክዎ እንደገና ይፈርሙ።"
        )

    except Exception:
        logger.exception(
            "Unexpected signature handler error"
        )

        await message.reply_text(
            "⚠️ ፊርማዎን ለመቀበል ችግር ተፈጥሯል። "
            "እንደገና ይሞክሩ።"
        )


# --------------------------------------------------
# SIGNATURE CONFIRMATION HANDLER
# --------------------------------------------------

async def signature_confirm_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Confirm the signature received from the Web App."""

    message = update.effective_message
    user = update.effective_user

    if not message or not user:
        return

    signature = context.user_data.get(
        "attendpro_signature"
    )

    if not signature:
        await message.reply_text(
            "❌ የተቀበለ ፊርማ የለም። "
            "እባክዎ መጀመሪያ ፊርማ ያድርጉ።"
        )
        return

    if signature.get("telegram_user_id") != user.id:
        await message.reply_text(
            "❌ ይህ ፊርማ ለሌላ ተጠቃሚ ነው።"
        )
        return

    context.user_data[
        "attendpro_signature_confirmed"
    ] = True

    await message.reply_text(
        "✅ ፊርማዎ በእርስዎ ተረጋግጧል።\n\n"
        "የAttendance ሂደቱን ለመቀጠል "
        "ወደ ቦታዎ እና የሠራተኛ መረጃዎ "
        "ጋር ይገናኛል።"
    )


# --------------------------------------------------
# CANCEL HANDLER
# --------------------------------------------------

async def cancel_handler(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
):
    """Clear temporary attendance/signature data."""

    if not update.effective_message:
        return

    context.user_data.pop("attendpro_signature", None)
    context.user_data.pop(
        "attendpro_signature_confirmed",
        None,
    )
    context.user_data.pop("attendpro_gps", None)

    await update.effective_message.reply_text(
        "❌ ሂደቱ ተሰርዟል። "
        "እንደገና ሲፈልጉ ከምናሌው ይጀምሩ።"
    )


# --------------------------------------------------
# TELEGRAM ERROR HANDLER
# --------------------------------------------------

async def telegram_error_handler(
    update: object,
    context: ContextTypes.DEFAULT_TYPE,
):
    logger.error(
        "Telegram update processing error",
        exc_info=context.error,
    )


# --------------------------------------------------
# APPLICATION LIFESPAN
# --------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    global telegram_app

    init_db()
    logger.info("AttendPro database initialized.")

    if not BOT_TOKEN:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is missing."
        )

    if not WEBHOOK_URL:
        raise RuntimeError(
            "WEBHOOK_URL is missing."
        )

    if not WEBHOOK_SECRET:
        raise RuntimeError(
            "WEBHOOK_SECRET is missing."
        )

    telegram_app = (
        Application.builder()
        .token(BOT_TOKEN)
        .updater(None)
        .build()
    )

    try:

        # ------------------------------------------
        # COMMAND HANDLERS
        # ------------------------------------------

        telegram_app.add_handler(
            CommandHandler("start", start)
        )

        telegram_app.add_handler(
            CommandHandler("help", help_command)
        )

        # ------------------------------------------
        # SIGNATURE WEB APP DATA
        # ------------------------------------------

        telegram_app.add_handler(
            MessageHandler(
                filters.StatusUpdate.WEB_APP_DATA,
                signature_webapp_handler,
            )
        )

        # ------------------------------------------
        # GPS LOCATION
        # ------------------------------------------

        telegram_app.add_handler(
            MessageHandler(
                filters.LOCATION,
                gps_location_handler,
            )
        )

        # ------------------------------------------
        # SIGNATURE CONFIRMATION
        # ------------------------------------------

        telegram_app.add_handler(
            MessageHandler(
                filters.TEXT
                & filters.Regex(
                    r"^🖊️ ፊርማዬን አረጋግጥ$"
                ),
                signature_confirm_handler,
            )
        )

        # ------------------------------------------
        # CANCEL
        # ------------------------------------------

        telegram_app.add_handler(
            MessageHandler(
                filters.TEXT
                & filters.Regex(r"^❌ ሰርዝ$"),
                cancel_handler,
            )
        )

        # ------------------------------------------
        # GENERAL MENU
        # ------------------------------------------

        telegram_app.add_handler(
            MessageHandler(
                filters.TEXT & ~filters.COMMAND,
                menu_handler,
            )
        )

        telegram_app.add_error_handler(
            telegram_error_handler
        )

        # ------------------------------------------
        # INITIALIZE / START
        # ------------------------------------------

        await telegram_app.initialize()
        await telegram_app.start()

        webhook_address = (
            f"{WEBHOOK_URL}/telegram/webhook"
        )

        await telegram_app.bot.set_webhook(
            url=webhook_address,
            secret_token=WEBHOOK_SECRET,
            allowed_updates=Update.ALL_TYPES,
        )

        bot_info = await telegram_app.bot.get_me()

        logger.info(
            "AttendPro Telegram Bot is active: @%s",
            bot_info.username,
        )

        logger.info(
            "Webhook configured successfully."
        )

        if ATTENDANCE_API_AVAILABLE:
            logger.info(
                "Attendance API router loaded."
            )
        else:
            logger.warning(
                "attendance_api.py is not installed yet."
            )

        yield

    except Exception:
        logger.exception(
            "AttendPro startup or runtime error."
        )
        raise

    finally:
        if telegram_app is not None:
            try:
                if telegram_app.running:
                    await telegram_app.stop()

                await telegram_app.shutdown()

                logger.info(
                    "AttendPro Telegram application stopped."
                )

            except Exception:
                logger.exception(
                    "Error while stopping Telegram application."
                )

            finally:
                telegram_app = None


# --------------------------------------------------
# FASTAPI APPLICATION
# --------------------------------------------------

app = FastAPI(
    title="AttendPro",
    description=(
        "Smart Workforce & Attendance Management System"
    ),
    version="1.0.4",
    lifespan=lifespan,
)


# --------------------------------------------------
# REGISTER API ROUTERS
# --------------------------------------------------

app.include_router(auth_router)
app.include_router(companies_router)
app.include_router(employees_router)
app.include_router(projects_router)

if ATTENDANCE_API_AVAILABLE:
    app.include_router(attendance_router)


# --------------------------------------------------
# TELEGRAM WEBHOOK
# --------------------------------------------------

@app.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str = Header(
        default=None
    ),
):
    if (
        not WEBHOOK_SECRET
        or x_telegram_bot_api_secret_token != WEBHOOK_SECRET
    ):
        raise HTTPException(
            status_code=403,
            detail="Invalid webhook secret",
        )

    if (
        telegram_app is None
        or not telegram_app.running
    ):
        raise HTTPException(
            status_code=503,
            detail="Telegram bot is not ready",
        )

    try:
        data = await request.json()

        update = Update.de_json(
            data=data,
            bot=telegram_app.bot,
        )

        await telegram_app.update_queue.put(update)

        return {"ok": True}

    except HTTPException:
        raise

    except Exception:
        logger.exception(
            "Failed to process Telegram webhook update."
        )

        raise HTTPException(
            status_code=400,
            detail="Could not process Telegram update",
        )


# --------------------------------------------------
# HOME PAGE
# --------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def home():
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport"
              content="width=device-width, initial-scale=1">
        <title>AttendPro</title>
    </head>

    <body style="
        font-family:Arial;
        text-align:center;
        padding:40px;
    ">

        <h1>AttendPro</h1>

        <h2>
            Smart Workforce & Attendance
            Management System
        </h2>

        <p>
            Workforce attendance and GPS verification platform.
        </p>

        <p>Application is running.</p>

        <p>Database monitoring is enabled.</p>

    </body>
    </html>
    """


# --------------------------------------------------
# APPLICATION HEALTH CHECK
# --------------------------------------------------

@app.get("/health")
def health():
    return {
        "status": "healthy",
        "application": "AttendPro",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),
    }


# --------------------------------------------------
# DATABASE HEALTH CHECK
# --------------------------------------------------

@app.get("/health/db")
def database_health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

        return {
            "status": "connected",
            "database": "PostgreSQL/SQLAlchemy",
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),
        }

    except SQLAlchemyError:
        logger.exception(
            "Database health check failed."
        )

        raise HTTPException(
            status_code=503,
            detail=(
                "Database connection could not be verified."
            ),
        )


# --------------------------------------------------
# API INFORMATION
# --------------------------------------------------

@app.get("/api")
def api_home():
    return {
        "message": "Welcome to AttendPro API",
        "version": "1.0.4",
    }
