async def main():
    print("🚀 Detective Bot is starting up...", flush=True)
    
    # 1. Start web server for cloud host health checks
    app = web.Application()
    app.router.add_get("/", handle_ping)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", 8080))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    print(f"🌐 Heartbeat server listening on port {port}", flush=True)

    # 2. Reset webhooks
    await bot.delete_webhook(drop_pending_updates=True)
    print("🤖 Telegram Polling started! Waiting for messages...", flush=True)

    # 3. Start Telegram polling
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
