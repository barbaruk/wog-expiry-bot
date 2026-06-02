import logging
import os
import json
from datetime import datetime, timedelta
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    filters, ContextTypes, ConversationHandler
)
import gspread
from google.oauth2.service_account import Credentials

# ── КОНФІГУРАЦІЯ ────────────────────────────────────────
BOT_TOKEN   = os.environ.get('BOT_TOKEN', '')
OWNER_ID    = int(os.environ.get('OWNER_ID', '6002347416'))
SHEET_ID    = os.environ.get('SHEET_ID', '')
CREDS_JSON  = os.environ.get('GOOGLE_CREDS', '')

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ── СТАНИ РОЗМОВИ ────────────────────────────────────────
ASK_NAME, ASK_EXPIRY, ASK_QTY, ASK_CATEGORY = range(4)

CATEGORIES = ['Солодощі', 'Снеки', 'Напої', 'Молочні',
              'Хліб/Випічка', 'Ковбаси/М\'ясо', 'Заморожені',
              'Тютюн', 'Гігієна', 'Авто', 'Інше']

# ── GOOGLE SHEETS ────────────────────────────────────────
def get_sheet():
    if not CREDS_JSON or not SHEET_ID:
        return None
    try:
        creds_dict = json.loads(CREDS_JSON)
        scopes = ['https://www.googleapis.com/auth/spreadsheets']
        creds  = Credentials.from_service_account_info(creds_dict, scopes=scopes)
        gc     = gspread.authorize(creds)
        sh     = gc.open_by_key(SHEET_ID)
        try:
            return sh.worksheet('Товари')
        except:
            ws = sh.add_worksheet('Товари', 1000, 8)
            ws.append_row(['Штрих-код','Назва','Категорія','Термін придатності',
                           'Кількість','Дата приймання','Днів залишилось','Статус'])
            return ws
    except Exception as e:
        logger.error(f'Sheet error: {e}')
        return None

def days_left(expiry_str):
    try:
        exp  = datetime.strptime(expiry_str, '%d.%m.%Y')
        diff = (exp - datetime.now().replace(hour=0,minute=0,second=0,microsecond=0)).days
        return diff
    except:
        return 999

def status_emoji(days):
    if days < 0:   return '⛔'
    if days <= 3:  return '🔴'
    if days <= 7:  return '🟠'
    if days <= 14: return '🟡'
    return '✅'

def save_product(barcode, name, category, expiry, qty):
    ws = get_sheet()
    if not ws:
        return False
    d = days_left(expiry)
    st = 'expired' if d<0 else 'critical' if d<=3 else 'warn' if d<=7 else 'ok'
    ws.append_row([
        barcode, name, category, expiry,
        qty, datetime.now().strftime('%d.%m.%Y'), d, st
    ])
    return True

def get_all_products():
    ws = get_sheet()
    if not ws:
        return []
    rows = ws.get_all_values()
    if len(rows) < 2:
        return []
    products = []
    for i, row in enumerate(rows[1:], start=2):
        if len(row) >= 5 and row[1]:
            products.append({
                'row': i,
                'barcode':  row[0],
                'name':     row[1],
                'category': row[2] if len(row)>2 else '',
                'expiry':   row[3] if len(row)>3 else '',
                'qty':      row[4] if len(row)>4 else '1',
                'days':     days_left(row[3]) if len(row)>3 else 999
            })
    return sorted(products, key=lambda x: x['days'])

def lookup_barcode(barcode):
    ws = get_sheet()
    if not ws:
        return None
    rows = ws.get_all_values()
    for row in rows[1:]:
        if row and str(row[0]).strip() == str(barcode).strip():
            return {'name': row[1], 'category': row[2] if len(row)>2 else ''}
    return None

# ── ПЕРЕВІРКА ДОСТУПУ ────────────────────────────────────
def check_owner(update: Update) -> bool:
    return update.effective_user.id == OWNER_ID

# ── КОМАНДИ ─────────────────────────────────────────────
async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return
    kb = [['➕ Додати товар', '📋 Список'],
          ['⚠️ Критичні', '📊 Статистика']]
    await update.message.reply_text(
        '📦 *WOG Трекер термінів придатності*\n\n'
        'Що робимо?',
        parse_mode='Markdown',
        reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
    )

async def cmd_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return
    await update.message.reply_text('⏳ Завантажую...')
    products = get_all_products()
    if not products:
        await update.message.reply_text('📦 Товарів ще немає. Додай перший!')
        return
    # Групуємо по статусу
    groups = {'⛔ Прострочено': [], '🔴 До 3 днів': [],
              '🟠 До 7 днів': [], '🟡 До 14 днів': [], '✅ В нормі': []}
    for p in products:
        d = p['days']
        if d < 0:   groups['⛔ Прострочено'].append(p)
        elif d <= 3: groups['🔴 До 3 днів'].append(p)
        elif d <= 7: groups['🟠 До 7 днів'].append(p)
        elif d <=14: groups['🟡 До 14 днів'].append(p)
        else:        groups['✅ В нормі'].append(p)

    text = f'📋 *Всього партій: {len(products)}*\n\n'
    for group, items in groups.items():
        if not items: continue
        text += f'*{group} ({len(items)})*\n'
        for p in items[:10]:  # max 10 на групу
            d = p['days']
            days_str = f'-{abs(d)} дн.' if d < 0 else f'{d} дн.'
            text += f'  • {p["name"]} — {days_str}, {p["qty"]} шт\n'
        if len(items) > 10:
            text += f'  _...ще {len(items)-10}_\n'
        text += '\n'
    await update.message.reply_text(text, parse_mode='Markdown')

async def cmd_critical(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return
    await update.message.reply_text('⏳ Перевіряю...')
    products = get_all_products()
    urgent = [p for p in products if p['days'] <= 7]
    if not urgent:
        await update.message.reply_text('✅ Все в нормі! Товарів що закінчуються до 7 днів немає.')
        return
    text = '⚠️ *Потребують уваги:*\n\n'
    for p in urgent:
        d = p['days']
        em = status_emoji(d)
        days_str = f'ПРОСТРОЧЕНО {abs(d)} дн.' if d < 0 else f'залишилось {d} дн.'
        text += f'{em} *{p["name"]}*\n'
        text += f'   до {p["expiry"]} ({days_str})\n'
        text += f'   {p["qty"]} шт · {p["category"]}\n\n'
    await update.message.reply_text(text, parse_mode='Markdown')

async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return
    products = get_all_products()
    expired  = sum(1 for p in products if p['days'] < 0)
    critical = sum(1 for p in products if 0 <= p['days'] <= 3)
    warn     = sum(1 for p in products if 4 <= p['days'] <= 7)
    ok       = sum(1 for p in products if p['days'] > 7)
    text = (
        f'📊 *Статистика магазину*\n\n'
        f'⛔ Прострочено: *{expired}*\n'
        f'🔴 До 3 днів: *{critical}*\n'
        f'🟠 До 7 днів: *{warn}*\n'
        f'✅ В нормі: *{ok}*\n'
        f'📦 Всього партій: *{len(products)}*'
    )
    await update.message.reply_text(text, parse_mode='Markdown')

# ── ДОДАВАННЯ ТОВАРУ ─────────────────────────────────────
async def add_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return ConversationHandler.END
    ctx.user_data.clear()
    await update.message.reply_text(
        '📷 *Додавання товару*\n\n'
        'Надішли штрих-код:\n'
        '• Сфотографуй штрих-код\n'
        '• Або введи цифри вручну',
        parse_mode='Markdown',
        reply_markup=ReplyKeyboardMarkup([['❌ Скасувати']], resize_keyboard=True)
    )
    return ASK_NAME

async def got_barcode_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """Обробка фото — просимо ввести код вручну"""
    if not check_owner(update): return ConversationHandler.END
    await update.message.reply_text(
        '📷 Фото отримав!\n\n'
        'Введи цифри штрих-коду вручну\n_(вони написані під смужками)_',
        parse_mode='Markdown'
    )
    return ASK_NAME

async def got_barcode_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return ConversationHandler.END
    text = update.message.text.strip()

    if text == '❌ Скасувати':
        return await cancel(update, ctx)

    # Перевіряємо чи це схоже на штрих-код (цифри)
    if text.isdigit() and len(text) >= 4:
        ctx.user_data['barcode'] = text
        # Шукаємо в базі
        existing = lookup_barcode(text)
        if existing:
            ctx.user_data['name']     = existing['name']
            ctx.user_data['category'] = existing['category']
            await update.message.reply_text(
                f'✅ Знайшов в базі: *{existing["name"]}*\n\n'
                f'Введи термін придатності\n_(формат: 27.06.2026)_',
                parse_mode='Markdown'
            )
            return ASK_EXPIRY
        else:
            await update.message.reply_text(
                f'🆕 Новий товар (код: `{text}`)\n\nВведи назву товару:',
                parse_mode='Markdown'
            )
            return ASK_NAME
    else:
        # Це назва товару
        ctx.user_data['barcode'] = ''
        ctx.user_data['name']    = text
        await update.message.reply_text(
            f'Товар: *{text}*\n\nВибери категорію:',
            parse_mode='Markdown',
            reply_markup=ReplyKeyboardMarkup(
                [[c] for c in CATEGORIES] + [['❌ Скасувати']],
                resize_keyboard=True
            )
        )
        return ASK_CATEGORY

async def got_name(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return ConversationHandler.END
    text = update.message.text.strip()
    if text == '❌ Скасувати':
        return await cancel(update, ctx)
    ctx.user_data['name'] = text
    await update.message.reply_text(
        f'Товар: *{text}*\n\nВибери категорію:',
        parse_mode='Markdown',
        reply_markup=ReplyKeyboardMarkup(
            [[c] for c in CATEGORIES] + [['❌ Скасувати']],
            resize_keyboard=True
        )
    )
    return ASK_CATEGORY

async def got_category(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return ConversationHandler.END
    text = update.message.text.strip()
    if text == '❌ Скасувати':
        return await cancel(update, ctx)
    ctx.user_data['category'] = text
    await update.message.reply_text(
        f'Категорія: *{text}*\n\n'
        f'Введи термін придатності\n_(формат: 27.06.2026)_',
        parse_mode='Markdown',
        reply_markup=ReplyKeyboardMarkup([['❌ Скасувати']], resize_keyboard=True)
    )
    return ASK_EXPIRY

async def got_expiry(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return ConversationHandler.END
    text = update.message.text.strip()
    if text == '❌ Скасувати':
        return await cancel(update, ctx)

    # Перевіряємо формат
    try:
        exp = datetime.strptime(text, '%d.%m.%Y')
        ctx.user_data['expiry'] = text
    except:
        await update.message.reply_text(
            '❌ Невірний формат!\nВведи так: *27.06.2026*',
            parse_mode='Markdown'
        )
        return ASK_EXPIRY

    d = days_left(text)
    em = status_emoji(d)
    days_str = f'ПРОСТРОЧЕНО {abs(d)} дн.' if d < 0 else f'{d} дн. залишилось'

    await update.message.reply_text(
        f'Термін: *{text}* {em} _{days_str}_\n\nКількість (шт)?',
        parse_mode='Markdown',
        reply_markup=ReplyKeyboardMarkup(
            [['1','2','3'],['5','10','12'],['24','48'],['❌ Скасувати']],
            resize_keyboard=True
        )
    )
    return ASK_QTY

async def got_qty(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return ConversationHandler.END
    text = update.message.text.strip()
    if text == '❌ Скасувати':
        return await cancel(update, ctx)

    try:
        qty = int(text)
    except:
        await update.message.reply_text('Введи число:')
        return ASK_QTY

    d = ctx.user_data
    expiry   = d.get('expiry','')
    name     = d.get('name','')
    category = d.get('category','Інше')
    barcode  = d.get('barcode','')
    days     = days_left(expiry)
    em       = status_emoji(days)

    # Зберігаємо
    ok = save_product(barcode, name, category, expiry, qty)

    if ok:
        days_str = f'ПРОСТРОЧЕНО {abs(days)} дн.' if days < 0 else f'{days} дн. залишилось'
        msg = (
            f'✅ *Збережено!*\n\n'
            f'📦 {name}\n'
            f'📁 {category}\n'
            f'📅 до {expiry} {em} _{days_str}_\n'
            f'🔢 {qty} шт.'
        )
    else:
        msg = (
            f'⚠️ *Збережено локально*\n\n'
            f'Google Sheets не підключено.\n'
            f'Налаштуй SHEET_ID та GOOGLE_CREDS.'
        )

    kb = [['➕ Додати ще', '📋 Список'],
          ['⚠️ Критичні', '🏠 Меню']]
    await update.message.reply_text(
        msg, parse_mode='Markdown',
        reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
    )
    ctx.user_data.clear()
    return ConversationHandler.END

async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    kb = [['➕ Додати товар', '📋 Список'],
          ['⚠️ Критичні', '📊 Статистика']]
    await update.message.reply_text(
        '❌ Скасовано',
        reply_markup=ReplyKeyboardMarkup(kb, resize_keyboard=True)
    )
    return ConversationHandler.END

# ── ЩОДЕННЕ НАГАДУВАННЯ ─────────────────────────────────
async def daily_reminder(ctx: ContextTypes.DEFAULT_TYPE):
    products = get_all_products()
    urgent   = [p for p in products if p['days'] <= 7]
    if not urgent:
        return
    text = '🌅 *Доброго ранку! Перевір терміни:*\n\n'
    for p in urgent:
        d  = p['days']
        em = status_emoji(d)
        days_str = f'ПРОСТРОЧЕНО {abs(d)} дн.' if d < 0 else f'залишилось {d} дн.'
        text += f'{em} *{p["name"]}* — {days_str}, {p["qty"]} шт\n'
    await ctx.bot.send_message(chat_id=OWNER_ID, text=text, parse_mode='Markdown')

# ── ОБРОБНИК КНОПОК ──────────────────────────────────────
async def handle_buttons(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not check_owner(update): return
    text = update.message.text
    if text == '📋 Список':       await cmd_list(update, ctx)
    elif text == '⚠️ Критичні':  await cmd_critical(update, ctx)
    elif text == '📊 Статистика': await cmd_stats(update, ctx)
    elif text == '🏠 Меню':       await cmd_start(update, ctx)
    elif text == '➕ Додати ще':  await add_start(update, ctx)

# ── ЗАПУСК ───────────────────────────────────────────────
def main():
    app = Application.builder().token(BOT_TOKEN).build()

    # Conversation handler для додавання товару
    conv = ConversationHandler(
        entry_points=[
            CommandHandler('add', add_start),
            MessageHandler(filters.Regex('^➕ Додати товар$'), add_start),
            MessageHandler(filters.Regex('^➕ Додати ще$'), add_start),
        ],
        states={
            ASK_NAME: [
                MessageHandler(filters.PHOTO, got_barcode_photo),
                MessageHandler(filters.TEXT & ~filters.COMMAND, got_barcode_text),
            ],
            ASK_CATEGORY: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, got_category),
            ],
            ASK_EXPIRY: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, got_expiry),
            ],
            ASK_QTY: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, got_qty),
            ],
        },
        fallbacks=[CommandHandler('cancel', cancel)],
    )

    app.add_handler(CommandHandler('start', cmd_start))
    app.add_handler(CommandHandler('list',  cmd_list))
    app.add_handler(conv)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_buttons))

    # Щоденне нагадування о 8:00
    app.job_queue.run_daily(
        daily_reminder,
        time=datetime.strptime('08:00', '%H:%M').time(),
        days=(0,1,2,3,4,5,6)
    )

    logger.info('Бот запущено!')
    app.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    main()
