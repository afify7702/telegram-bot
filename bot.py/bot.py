import os
import telebot

TOKEN = os.environ.get("BOT_TOKEN")
bot = telebot.TeleBot(TOKEN)

@bot.message_handler(commands=['start'])
def start(message):
    bot.reply_to(message, "اهلا بيك في البوت 🤖")

@bot.message_handler(func=lambda m: True)
def handle_link(message):
    text = message.text
    if "http" in text:
        bot.reply_to(message, "🕋 تلاوات الشيخ محمد عبادة كاملة\n\nقناته الرسمية:\nhttps://www.youtube.com/@mohoobada\n\nالقرآن كاملا بصوته:\nhttps://www.youtube.com/results?search_query=الشيخ+محمد+عبادة+القرآن+الكريم+كاملا")
    else:
        bot.reply_to(message, "ابعت لينك، وانا اجيبلك تلاوات الشيخ محمد عبادة كاملة ❤️")

bot.polling()
