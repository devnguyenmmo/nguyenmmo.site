"""Telegram WebApp launcher bot for the Comment Verification microservice."""

import os
from telegram import KeyboardButton, ReplyKeyboardMarkup, Update, WebAppInfo
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    web_app_url = os.environ.get("WEB_APP_URL", "")
    button = KeyboardButton(
        text="Mở web",
        web_app=WebAppInfo(url=web_app_url),
    )
    keyboard = ReplyKeyboardMarkup([[button]], resize_keyboard=True)
    await update.message.reply_text(
        "Bấm nút bên dưới để mở web:",
        reply_markup=keyboard,
    )


def main():
    bot_token = os.environ["BOT_TOKEN"]
    application = ApplicationBuilder().token(bot_token).build()
    application.add_handler(CommandHandler("start", start))
    application.run_polling()


if __name__ == "__main__":
    main()
