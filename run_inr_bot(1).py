"""
Run INR Escrow Bot only
"""
import sys
import types
import os

if sys.version_info >= (3, 13):
    sys.modules["imghdr"] = types.ModuleType("imghdr")

def main():
    inr_token = os.getenv("INR_BOT_TOKEN")
    if not inr_token:
        print("❌ ERROR: INR_BOT_TOKEN not set!")
        sys.exit(1)
    
    print("✅ INR Escrow Bot - Starting...")
    
    import inr_bot
    from telegram.ext import ApplicationBuilder, CommandHandler
    
    inr_bot.load_history()
    
    app = ApplicationBuilder().token(inr_token).build()
    
    app.add_handler(CommandHandler("start", inr_bot.start))
    app.add_handler(CommandHandler("help", inr_bot.help_command))
    app.add_handler(CommandHandler("add", inr_bot.add_deal))
    app.add_handler(CommandHandler("close", inr_bot.close_deal))
    app.add_handler(CommandHandler("refund", inr_bot.refund_deal))
    app.add_handler(CommandHandler("active_deals", inr_bot.active_deals_command))
    app.add_handler(CommandHandler("stats", inr_bot.stats_command))
    app.add_handler(CommandHandler("adminwise", inr_bot.adminwise_command))
    
    print(f"✅ INR Escrow Bot is running (Admins: {len(inr_bot.ADMINS)})")
    print("✅ Bot is now polling for updates...")
    
    app.run_polling()

if __name__ == "__main__":
    main()
