import sys
import types
if sys.version_info >= (3, 13):
    sys.modules["imghdr"] = types.ModuleType("imghdr")

from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes
import os
import json
import re
import random
import string
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
import psycopg2
from psycopg2.extras import RealDictCursor

BOT_TOKEN = os.getenv("INR_BOT_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")

admin_ids_str = os.getenv("INR_ADMINS", "")
ADMINS = [int(id.strip()) for id in admin_ids_str.split(',') if id.strip().isdigit()] if admin_ids_str else []

active_deals = {}
deal_history = []

HISTORY_FILE = "inr_deal_history.json"

ESCROW_FEE_PERCENT = Decimal("4.0")
MINIMUM_FEE = Decimal("10.0")

class DecimalEncoder(json.JSONEncoder):
    """Custom JSON encoder to handle Decimal objects"""
    def default(self, obj):
        if isinstance(obj, Decimal):
            return float(obj)
        return super().default(obj)

def get_db_connection():
    """Create a database connection"""
    try:
        conn = psycopg2.connect(DATABASE_URL)
        return conn
    except Exception as e:
        print(f"❌ Database connection error: {e}")
        return None

def load_history():
    """Load all deals from database and reconcile with JSON fallback if exists"""
    global deal_history, active_deals
    try:
        conn = get_db_connection()
        if not conn:
            print("⚠️ Database not available, trying JSON fallback")
            load_history_from_json()
            return
        
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM deals ORDER BY created_at ASC")
            rows = cur.fetchall()
            
            deal_history = []
            active_deals = {}
            db_trade_ids = set()
            
            for row in rows:
                deal = dict(row)
                deal['received_amount'] = Decimal(str(deal['received_amount']))
                deal['release_amount'] = Decimal(str(deal['release_amount']))
                deal['escrow_fee'] = Decimal(str(deal['escrow_fee']))
                deal['created_at'] = deal['created_at'].isoformat() if deal['created_at'] else None
                db_trade_ids.add(deal['trade_id'])
                
                if deal['status'] == 'active':
                    active_deals[deal['trade_id']] = deal
                else:
                    deal_history.append(deal)
            
            print(f"✅ Loaded {len(deal_history)} completed deals and {len(active_deals)} active deals from database")
        
        conn.close()
        
        reconcile_json_fallback_deals(db_trade_ids)
        
    except Exception as e:
        print(f"⚠️ Error loading from database: {e}")
        load_history_from_json()

def reconcile_json_fallback_deals(db_trade_ids):
    """After database loads, check for JSON fallback deals and import any missing ones"""
    global deal_history, active_deals
    
    json_file = HISTORY_FILE if os.path.exists(HISTORY_FILE) else None
    
    if not json_file:
        return
    
    try:
        with open(json_file, 'r') as f:
            json_deals = json.load(f)
        
        if not json_deals:
            return
        
        imported = 0
        for deal in json_deals:
            if deal.get('trade_id') not in db_trade_ids:
                if 'status' not in deal:
                    deal['status'] = 'completed'
                
                if save_deal_to_db(deal, use_fallback=False):
                    imported += 1
                    if deal['status'] == 'active':
                        active_deals[deal['trade_id']] = deal
                    else:
                        deal_history.append(deal)
                else:
                    print(f"⚠️ Failed to reconcile deal from JSON: {deal.get('trade_id', 'Unknown')}")
        
        total_deals = len(json_deals)
        if imported > 0:
            print(f"✅ Reconciled {imported} deals from JSON fallback into database")
            
            if imported == total_deals:
                os.rename(json_file, f"{json_file}.reconciled")
                print(f"✅ JSON fallback file archived as {json_file}.reconciled")
            else:
                print(f"⚠️ Only {imported}/{total_deals} deals reconciled - keeping JSON file")
    
    except Exception as e:
        print(f"⚠️ Error reconciling JSON fallback: {e}")

def load_history_from_json():
    """Fallback: Load from JSON file or backup"""
    global deal_history, active_deals
    try:
        json_file = HISTORY_FILE if os.path.exists(HISTORY_FILE) else f"{HISTORY_FILE}.backup"
        
        if os.path.exists(json_file):
            with open(json_file, 'r') as f:
                all_deals = json.load(f)
            
            deal_history = []
            active_deals = {}
            
            for deal in all_deals:
                if deal.get('status') == 'active':
                    active_deals[deal['trade_id']] = deal
                else:
                    deal_history.append(deal)
            
            print(f"✅ Loaded {len(deal_history)} completed deals and {len(active_deals)} active deals from {json_file}")
        else:
            print("ℹ️ No JSON file found")
    except Exception as e:
        print(f"⚠️ Error loading JSON history: {e}")
        deal_history = []
        active_deals = {}

def save_deal_to_db(deal, use_fallback=True):
    """Save or update a single deal in the database"""
    try:
        conn = get_db_connection()
        if not conn:
            print("⚠️ Database not available")
            if use_fallback:
                save_all_to_json_fallback()
            return False
        
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO deals (
                    trade_id, deal_info, buyer, seller, deal_amount,
                    time_to_complete, payment_method, payment_bank,
                    received_amount, release_amount, escrow_fee,
                    escrowed_by, escrowed_by_name, escrowed_by_id,
                    created_at, status, original_message_id, chat_id
                ) VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT (trade_id) DO UPDATE SET
                    deal_info = EXCLUDED.deal_info,
                    buyer = EXCLUDED.buyer,
                    seller = EXCLUDED.seller,
                    deal_amount = EXCLUDED.deal_amount,
                    time_to_complete = EXCLUDED.time_to_complete,
                    payment_method = EXCLUDED.payment_method,
                    payment_bank = EXCLUDED.payment_bank,
                    received_amount = EXCLUDED.received_amount,
                    release_amount = EXCLUDED.release_amount,
                    escrow_fee = EXCLUDED.escrow_fee,
                    escrowed_by = EXCLUDED.escrowed_by,
                    escrowed_by_name = EXCLUDED.escrowed_by_name,
                    escrowed_by_id = EXCLUDED.escrowed_by_id,
                    status = EXCLUDED.status,
                    original_message_id = EXCLUDED.original_message_id,
                    chat_id = EXCLUDED.chat_id,
                    updated_at = CURRENT_TIMESTAMP
            """, (
                deal['trade_id'], deal.get('deal_info'), deal.get('buyer'), deal.get('seller'),
                deal.get('deal_amount'), deal.get('time_to_complete'), deal.get('payment_method'),
                deal.get('payment_bank'), deal['received_amount'], deal['release_amount'],
                deal['escrow_fee'], deal.get('escrowed_by'), deal.get('escrowed_by_name'),
                deal.get('escrowed_by_id'), deal.get('created_at'), deal['status'],
                deal.get('original_message_id'), deal.get('chat_id')
            ))
            conn.commit()
        
        conn.close()
        return True
    except Exception as e:
        print(f"⚠️ Error saving deal to database: {e}")
        if use_fallback:
            save_all_to_json_fallback()
        return False

def save_all_to_json_fallback():
    """Fallback: Save all deals (active + completed) to JSON when database fails"""
    try:
        all_deals = list(deal_history) + list(active_deals.values())
        with open(HISTORY_FILE, 'w') as f:
            json.dump(all_deals, f, indent=2, cls=DecimalEncoder)
        print(f"✅ Saved {len(all_deals)} deals to JSON fallback")
    except Exception as e:
        print(f"❌ CRITICAL: Failed to save to JSON fallback: {e}")

def migrate_json_to_db():
    """Migrate existing JSON data to database"""
    if not os.path.exists(HISTORY_FILE):
        return
    
    try:
        with open(HISTORY_FILE, 'r') as f:
            json_deals = json.load(f)
        
        if not json_deals:
            return
        
        migrated = 0
        failed = 0
        for deal in json_deals:
            if 'status' not in deal:
                deal['status'] = 'completed'
            
            # Convert numeric amounts from JSON to Decimal
            if 'received_amount' in deal:
                deal['received_amount'] = Decimal(str(deal['received_amount']))
            if 'release_amount' in deal:
                deal['release_amount'] = Decimal(str(deal['release_amount']))
            if 'escrow_fee' in deal:
                deal['escrow_fee'] = Decimal(str(deal['escrow_fee']))
            
            if save_deal_to_db(deal, use_fallback=False):
                migrated += 1
            else:
                failed += 1
                print(f"⚠️ Failed to migrate deal: {deal.get('trade_id', 'Unknown')}")
        
        if migrated > 0:
            print(f"✅ Migrated {migrated} deals from JSON to database")
            if failed > 0:
                print(f"⚠️ Failed to migrate {failed} deals - keeping JSON file")
            else:
                os.rename(HISTORY_FILE, f"{HISTORY_FILE}.backup")
                print(f"✅ JSON file backed up as {HISTORY_FILE}.backup")
        elif failed > 0:
            print(f"❌ Migration aborted: Database unavailable - JSON file preserved")
    except Exception as e:
        print(f"⚠️ Error migrating JSON to database: {e}")

def generate_trade_id():
    chars = string.ascii_uppercase + string.digits
    return "#TID" + "".join(random.choices(chars, k=6))

def convert_k_notation(amount_str):
    """Convert 'k' notation to actual numbers (e.g., 26k → 26000, 2.5k → 2500)"""
    if not amount_str:
        return None
    
    amount_str = amount_str.strip().replace(',', '')
    
    if amount_str.lower().endswith('k'):
        try:
            number = float(amount_str[:-1])
            return str(int(number * 1000))
        except ValueError:
            return amount_str
    
    return amount_str

def parse_deal_text(text):
    deal_info = re.search(r"DEAL INFO\s*:\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    buyer = re.search(r"BUYER\s*:\s*(@?\w+)", text, re.IGNORECASE)
    seller = re.search(r"SELLER\s*:\s*(@?\w+)", text, re.IGNORECASE)
    deal_amount = re.search(r"DEAL AMOUNT\s*:\s*₹?([\d,.]+k?)", text, re.IGNORECASE)
    time_to_complete = re.search(r"TIME TO COMPLETE DEAL\s*:\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    payment_method = re.search(r"PAYMENT METHOD\s*:\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    payment_bank = re.search(r"PAYMENT FROM WHICH BANK.*?:\s*(.+?)(?:\n|$)", text, re.IGNORECASE)
    
    deal_amount_str = deal_amount.group(1).strip() if deal_amount else None
    deal_amount_converted = convert_k_notation(deal_amount_str) if deal_amount_str else None
    
    return {
        "deal_info": deal_info.group(1).strip() if deal_info else None,
        "buyer": buyer.group(1).strip() if buyer else None,
        "seller": seller.group(1).strip() if seller else None,
        "deal_amount": deal_amount_converted,
        "time_to_complete": time_to_complete.group(1).strip() if time_to_complete else None,
        "payment_method": payment_method.group(1).strip() if payment_method else None,
        "payment_bank": payment_bank.group(1).strip() if payment_bank else None
    }

async def add_deal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message.reply_to_message:
        await update.message.reply_text("❌ Please reply to a deal message with `/add <received_amount>`")
        return
    
    user_id = update.message.from_user.id
    if not ADMINS or user_id not in ADMINS:
        await update.message.reply_text("❌ Only admins can add deals.")
        return
    
    if not context.args:
        await update.message.reply_text("❌ Please specify the received amount.\nUsage: `/add 6240` or `/add 6.24k`", parse_mode='Markdown')
        return
    
    try:
        amount_str = convert_k_notation(context.args[0])
        if not amount_str:
            await update.message.reply_text("❌ Invalid amount. Please enter a valid number.")
            return
        received_amount = Decimal(amount_str.replace(',', ''))
    except (ValueError, AttributeError):
        await update.message.reply_text("❌ Invalid amount. Please enter a valid number.")
        return
    
    if received_amount < MINIMUM_FEE:
        await update.message.reply_text(f"❌ Received amount must be at least ₹{MINIMUM_FEE:.0f} (minimum escrow fee).\nYou entered: ₹{received_amount:.2f}")
        return
    
    original_text = update.message.reply_to_message.text
    deal_data = parse_deal_text(original_text)
    
    if not deal_data["buyer"] or not deal_data["seller"]:
        await update.message.reply_text("❌ Could not parse deal. Make sure the message includes BUYER and SELLER.")
        return
    
    if not deal_data["buyer"].startswith('@'):
        deal_data["buyer"] = f"@{deal_data['buyer']}"
    if not deal_data["seller"].startswith('@'):
        deal_data["seller"] = f"@{deal_data['seller']}"
    
    # Calculate escrow fee: 4% of received, with minimum ₹10
    percent_fee = (received_amount * ESCROW_FEE_PERCENT / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    escrow_fee = max(percent_fee, MINIMUM_FEE)
    release_amount = (received_amount - escrow_fee).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    
    trade_id = generate_trade_id()
    
    admin_username = update.message.from_user.username
    if admin_username:
        admin_username = f"@{admin_username}"
    else:
        admin_username = f"User_{user_id}"
    
    admin_first_name = update.message.from_user.first_name or ""
    admin_last_name = update.message.from_user.last_name or ""
    admin_full_name = f"{admin_first_name} {admin_last_name}".strip() or "Admin"
    
    deal = {
        'trade_id': trade_id,
        'deal_info': deal_data['deal_info'] or "No info",
        'buyer': deal_data['buyer'],
        'seller': deal_data['seller'],
        'deal_amount': deal_data['deal_amount'],
        'time_to_complete': deal_data['time_to_complete'],
        'payment_method': deal_data['payment_method'],
        'payment_bank': deal_data['payment_bank'],
        'received_amount': received_amount,
        'release_amount': release_amount,
        'escrow_fee': escrow_fee,
        'escrowed_by': admin_username,
        'escrowed_by_name': admin_full_name,
        'escrowed_by_id': user_id,
        'created_at': datetime.now().isoformat(),
        'status': 'active',
        'original_message_id': update.message.reply_to_message.message_id,
        'chat_id': update.message.chat_id
    }
    
    active_deals[trade_id] = deal
    if not save_deal_to_db(deal):
        print(f"⚠️ Database save failed for {trade_id}, deal kept in memory only")
    
    response = f"""
💰 <b>Received Amount : ₹{received_amount:.2f}</b>
🏦 <b>Release Amount : ₹{release_amount:.2f}</b>
🆔 <b>Trade ID: {trade_id}</b>

<b>Continue the Deal</b>
👤 <b>Buyer :</b> {deal_data['buyer']}
👤 <b>Seller :</b> {deal_data['seller']}

🔐 <b>Escrowed By :</b> {admin_username}
"""
    
    await context.bot.send_message(
        chat_id=update.message.chat_id,
        text=response,
        parse_mode='HTML',
        reply_to_message_id=update.message.reply_to_message.message_id
    )
    
    try:
        await update.message.delete()
    except Exception as e:
        print(f"⚠️ Could not delete /add command message: {e}")
    
    print(f"✅ Deal {trade_id} created: ₹{received_amount:.2f} → ₹{release_amount:.2f} (Fee: ₹{escrow_fee:.2f})")

async def close_deal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    if not ADMINS or user_id not in ADMINS:
        await update.message.reply_text("❌ Only admins can close deals.")
        return
    
    if not update.message.reply_to_message:
        await update.message.reply_text("❌ Please reply to the deal message with `/close`")
        return
    
    original_message_id = update.message.reply_to_message.message_id
    chat_id = update.message.chat_id
    
    trade_id = None
    for tid, deal in active_deals.items():
        if deal.get('original_message_id') == original_message_id and deal.get('chat_id') == chat_id:
            trade_id = tid
            break
    
    if not trade_id:
        await update.message.reply_text("❌ No active deal found for this message.")
        return
    
    deal = active_deals.pop(trade_id)
    deal['status'] = 'completed'
    deal_history.append(deal)
    if not save_deal_to_db(deal):
        print(f"⚠️ Database save failed for completed deal {trade_id}")
    
    response = f"""
✅ <b>Deal Completed</b>
🆔 <b>Trade ID: {trade_id}</b>
📤 <b>Released: ₹{deal['release_amount']:.2f}</b>

<b>Buyer :</b> {deal['buyer']}
<b>Seller :</b> {deal['seller']}

🔐 <b>Escrowed By :</b> {deal['escrowed_by']}
"""
    
    await context.bot.send_message(
        chat_id=update.message.chat_id,
        text=response,
        parse_mode='HTML',
        reply_to_message_id=original_message_id
    )
    
    try:
        await update.message.delete()
    except Exception as e:
        print(f"⚠️ Could not delete /close command message: {e}")
    
    print(f"✅ Deal {trade_id} closed and released ₹{deal['release_amount']:.2f}")

async def refund_deal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    if not ADMINS or user_id not in ADMINS:
        await update.message.reply_text("❌ Only admins can refund deals.")
        return
    
    if not update.message.reply_to_message:
        await update.message.reply_text("❌ Please reply to the deal message with `/refund`")
        return
    
    original_message_id = update.message.reply_to_message.message_id
    chat_id = update.message.chat_id
    
    trade_id = None
    for tid, deal in active_deals.items():
        if deal.get('original_message_id') == original_message_id and deal.get('chat_id') == chat_id:
            trade_id = tid
            break
    
    if not trade_id:
        await update.message.reply_text("❌ No active deal found for this message.")
        return
    
    deal = active_deals.pop(trade_id)
    deal['status'] = 'refunded'
    deal_history.append(deal)
    if not save_deal_to_db(deal):
        print(f"⚠️ Database save failed for refunded deal {trade_id}")
    
    response = f"""
✅ <b>Deal Refunded</b>
🆔 <b>Trade ID: {trade_id}</b>
📤 <b>Refunded: ₹{deal['release_amount']:.2f}</b>

<b>Buyer :</b> {deal['buyer']}
<b>Seller :</b> {deal['seller']}

🔐 <b>Escrowed By :</b> {deal['escrowed_by']}
"""
    
    await context.bot.send_message(
        chat_id=update.message.chat_id,
        text=response,
        parse_mode='HTML',
        reply_to_message_id=original_message_id
    )
    
    try:
        await update.message.delete()
    except Exception as e:
        print(f"⚠️ Could not delete /refund command message: {e}")
    
    print(f"✅ Deal {trade_id} refunded: ₹{deal['release_amount']:.2f}")

async def active_deals_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    if not ADMINS or user_id not in ADMINS:
        await update.message.reply_text("❌ Only admins can view active deals.")
        return
    
    if not active_deals:
        await update.message.reply_text("📭 No active deals at the moment.")
        return
    
    message = f"📊 *Active INR Deals* ({len(active_deals)} total)\n\n"
    
    for trade_id, deal in active_deals.items():
        message += f"🆔 *{trade_id}*\n"
        message += f"📝 Info: {deal['deal_info'][:50]}...\n" if len(deal.get('deal_info', '')) > 50 else f"📝 Info: {deal.get('deal_info', 'N/A')}\n"
        message += f"👤 Buyer: {deal['buyer']}\n"
        message += f"👤 Seller: {deal['seller']}\n"
        message += f"💰 Received: ₹{deal['received_amount']:.2f}\n"
        message += f"🏦 Release: ₹{deal['release_amount']:.2f}\n"
        message += f"💵 Fee: ₹{deal['escrow_fee']:.2f}\n"
        message += f"🔐 By: {deal['escrowed_by']}\n"
        message += "─────────────────\n"
    
    await update.message.reply_text(message, parse_mode='Markdown')

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_username = update.message.from_user.username
    if not user_username:
        await update.message.reply_text("❌ You need to set a Telegram username to use this command.")
        return
    
    user_username = f"@{user_username}"
    user_username_lower = user_username.lower()
    
    # Only count buyer and seller deals (NOT admin/escrowed_by) - case-insensitive
    user_deals = [d for d in deal_history if d.get('buyer', '').lower() == user_username_lower or d.get('seller', '').lower() == user_username_lower]
    
    if not user_deals:
        await update.message.reply_text("📭 You have no completed deals yet.")
        return
    
    total_volume = sum(d['release_amount'] for d in user_deals)
    total_deals = len(user_deals)
    highest_deal = max((d['release_amount'] for d in user_deals), default=0)
    
    # Only count ongoing deals where user is buyer or seller (NOT admin) - case-insensitive
    ongoing = [d for d in active_deals.values() if d.get('buyer', '').lower() == user_username_lower or d.get('seller', '').lower() == user_username_lower]
    ongoing_count = len(ongoing)
    
    # Calculate ranking based on buyers and sellers only (exclude admins) - case-insensitive
    all_users = {}
    for d in deal_history:
        for user in [d.get('buyer'), d.get('seller')]:
            if user:
                user_lower = user.lower()
                all_users[user_lower] = all_users.get(user_lower, 0) + d['release_amount']
    
    sorted_users = sorted(all_users.items(), key=lambda x: x[1], reverse=True)
    rank = next((i + 1 for i, (u, _) in enumerate(sorted_users) if u == user_username_lower), 0)
    
    message = f"""
📊 *Participant Stats for {user_username} (INR)*

👑 Ranking: #{rank}
📈 Total Volume: ₹{total_volume:.2f}
🔢 Total Deals: {total_deals}
⏳ Ongoing Deals: {ongoing_count}
⚡ Highest Deal: ₹{highest_deal:.2f}

📊 Always use @Escrow\_Pagal for safer transactions!
"""
    
    await update.message.reply_text(message, parse_mode='Markdown')

async def adminwise_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.message.from_user.id
    if not ADMINS or user_id not in ADMINS:
        await update.message.reply_text("❌ Only admins can use this command.")
        return
    
    today = datetime.now().date()
    
    admin_stats = {}
    
    # Calculate stats from active deals (created today)
    for trade_id, deal in active_deals.items():
        created_at = deal.get('created_at')
        if not created_at:
            continue
        
        try:
            deal_date = datetime.fromisoformat(created_at).date()
            if deal_date == today:
                admin_id = deal.get('escrowed_by_id')
                admin_name = deal.get('escrowed_by_name', 'Admin')
                received = deal.get('received_amount', 0)
                
                if admin_id:
                    if admin_id not in admin_stats:
                        admin_stats[admin_id] = {
                            'name': admin_name,
                            'total_held': 0,
                            'deals_count': 0
                        }
                    admin_stats[admin_id]['total_held'] += received
                    admin_stats[admin_id]['deals_count'] += 1
        except (ValueError, AttributeError):
            continue
    
    # Calculate stats from completed deals (created today)
    for deal in deal_history:
        created_at = deal.get('created_at')
        if not created_at:
            continue
        
        try:
            deal_date = datetime.fromisoformat(created_at).date()
            if deal_date == today:
                admin_id = deal.get('escrowed_by_id')
                admin_name = deal.get('escrowed_by_name', 'Admin')
                received = deal.get('received_amount', 0)
                
                if admin_id:
                    if admin_id not in admin_stats:
                        admin_stats[admin_id] = {
                            'name': admin_name,
                            'total_held': 0,
                            'deals_count': 0
                        }
                    admin_stats[admin_id]['total_held'] += received
                    admin_stats[admin_id]['deals_count'] += 1
        except (ValueError, AttributeError):
            continue
    
    if not admin_stats:
        await update.message.reply_text("📭 No deals created today yet.")
        return
    
    # Sort by total held amount
    sorted_admins = sorted(admin_stats.items(), key=lambda x: x[1]['total_held'], reverse=True)
    
    message = f"📊 *Admin Volume Today ({today.strftime('%d %b %Y')})*\n\n"
    
    for admin_id, stats in sorted_admins:
        message += f"*👤 {stats['name']}: ₹{stats['total_held']:.2f}*\n"
    
    total_held = sum(s['total_held'] for s in admin_stats.values())
    
    message += f"\n*💰 Total Today: ₹{total_held:.2f}*"
    
    await update.message.reply_text(message, parse_mode='Markdown')

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    welcome_message = """
🇮🇳 *Welcome to P.A.G.A.L INR Transactions Bot!*

This bot manages INR escrow transactions with a 4% fee (minimum ₹10).

*How to Use:*
1. Post a deal message with this format:
```
DEAL INFO : Description
BUYER : @username
SELLER : @username
DEAL AMOUNT : 10000
TIME TO COMPLETE DEAL : 24 hours
PAYMENT METHOD : UPI
PAYMENT FROM WHICH BANK : HDFC
```

2. Admin replies with `/add <received_amount>`
   Example: `/add 6240`
   Note: Minimum ₹10 received amount required

3. Bot calculates release amount:
   - For small deals: Fee = ₹10, Release = Received - ₹10
   - For larger deals: Fee = 4%, Release = Received / 1.04

*Commands:*
📊 /active_deals - View active deals (Admin)
🔐 /close - Reply to deal message to close (Admin)
🔄 /refund - Reply to deal message to refund (Admin)
📈 /stats - View your statistics
📊 /adminwise - View daily admin stats (Admin)
ℹ️ /help - Show this message
"""
    await update.message.reply_text(welcome_message, parse_mode='Markdown')

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await start(update, context)

def main():
    if not BOT_TOKEN:
        print("❌ Error: INR_BOT_TOKEN environment variable not set!")
        print("Please set your Telegram bot token in Secrets.")
        return
    
    migrate_json_to_db()
    load_history()
    
    app = ApplicationBuilder().token(BOT_TOKEN).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("add", add_deal))
    app.add_handler(CommandHandler("close", close_deal))
    app.add_handler(CommandHandler("refund", refund_deal))
    app.add_handler(CommandHandler("active_deals", active_deals_command))
    app.add_handler(CommandHandler("stats", stats_command))
    app.add_handler(CommandHandler("adminwise", adminwise_command))
    
    print("✅ P.A.G.A.L INR Transactions Bot is running...")
    print(f"✅ Admins configured: {len(ADMINS)}")
    print(f"✅ Escrow fee: {ESCROW_FEE_PERCENT}% (minimum ₹{MINIMUM_FEE:.0f})")
    app.run_polling()

if __name__ == "__main__":
    main()
