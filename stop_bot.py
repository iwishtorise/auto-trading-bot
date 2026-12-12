import os

def stop_bot():
    print("Stopping bot...")
    if os.path.exists('bot.pid'):
        with open('bot.pid', 'r') as pid_file:
            pid = pid_file.read().strip()
        if pid:
            try:
                os.kill(int(pid), 9)
                print(f"Terminated process PID {pid}")
            except Exception as e:
                print(f"Could not kill PID {pid}: {e}")
        os.remove('bot.pid')
    else:
        print("No bot.pid found.")
    print("Bot stopped. Open positions were NOT closed automatically.")

if __name__ == "__main__":
    stop_bot()
