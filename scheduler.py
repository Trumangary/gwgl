# -*- coding: utf-8 -*-
import os
import sys
import subprocess
import threading
import time
from datetime import datetime, timedelta
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
import sqlite3
from config import DB_PATH
from utils.logger import log_operation
from utils.backup import perform_backup

_scheduler = None
_restart_enabled = False
_restart_hour = 2
_restart_minute = 0
_restart_pid = None


def get_restart_config():
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('''
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        conn.commit()
        c.execute("SELECT value FROM system_settings WHERE key = 'restart_enabled'")
        enabled_row = c.fetchone()
        enabled = enabled_row[0] == '1' if enabled_row else False
        c.execute("SELECT value FROM system_settings WHERE key = 'restart_hour'")
        hour_row = c.fetchone()
        hour = int(hour_row[0]) if hour_row else 2
        c.execute("SELECT value FROM system_settings WHERE key = 'restart_minute'")
        minute_row = c.fetchone()
        minute = int(minute_row[0]) if minute_row else 0
        conn.close()
        return enabled, hour, minute
    except:
        return False, 2, 0


def save_restart_config(enabled, hour, minute):
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute('''
            CREATE TABLE IF NOT EXISTS system_settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        ''')
        c.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('restart_enabled', ?)", 
                  ('1' if enabled else '0',))
        c.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('restart_hour', ?)", 
                  (str(hour),))
        c.execute("INSERT OR REPLACE INTO system_settings (key, value) VALUES ('restart_minute', ?)", 
                  (str(minute),))
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"保存配置失败: {e}")
        return False


def get_next_run_time():
    try:
        enabled, hour, minute = get_restart_config()
        if not enabled:
            return None
        now = datetime.now()
        next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if next_run <= now:
            next_run = next_run + timedelta(days=1)
        return next_run
    except:
        return None


def perform_restart():
    global _restart_pid
    log_operation('重启', 0, '系统自动重启', '', '127.0.0.1')
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] 系统正在重启（等待3秒后执行）...")
    _restart_pid = os.getpid()
    
    def restart_after_delay():
        time.sleep(3)
        try:
            from tray import stop_tray
            stop_tray()
            print("🧹 托盘图标已停止")
        except Exception as e:
            print(f"停止托盘失败: {e}")
        try:
            pid_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gwgl.pid')
            if os.path.exists(pid_file):
                os.remove(pid_file)
                print("🧹 PID 文件已清理")
        except Exception as e:
            print(f"清理 PID 文件失败: {e}")
        python = sys.executable
        script = os.path.abspath(sys.argv[0])
        subprocess.Popen([python, script])
        sys.exit(0)
    
    threading.Thread(target=restart_after_delay, daemon=True).start()


def weekly_summary_job():
    """每周一 00:10 自动生成上一周总结（含 AI 综述，同步生成）"""
    try:
        from utils.weekly_summary import generate_previous_week
        generate_previous_week(ai='sync')
    except Exception as e:
        print(f"⚠️ 周总结生成失败: {e}")


def init_scheduler():
    global _scheduler, _restart_enabled, _restart_hour, _restart_minute
    _scheduler = BackgroundScheduler()
    _restart_enabled, _restart_hour, _restart_minute = get_restart_config()
    
    if _restart_enabled:
        trigger = CronTrigger(hour=_restart_hour, minute=_restart_minute)
        _scheduler.add_job(perform_restart, trigger, id='restart_job', replace_existing=True)
        next_run = get_next_run_time()
        if next_run:
            print(f"⏰ 定时重启已启用，下次重启时间: {next_run.strftime('%Y-%m-%d %H:%M:%S')}")
    else:
        print("⏰ 定时重启已禁用")
    
    backup_trigger = CronTrigger(hour=2, minute=30)
    _scheduler.add_job(perform_backup, backup_trigger, id='backup_job', replace_existing=True)
    print("⏰ 定时备份已启用（每天 02:30）")

    weekly_trigger = CronTrigger(day_of_week='mon', hour=0, minute=10)
    _scheduler.add_job(weekly_summary_job, weekly_trigger, id='weekly_summary_job', replace_existing=True)
    print("⏰ 周总结任务已启用（每周一 00:10 生成上一周总结）")
    
    _scheduler.start()
    print("✅ 定时调度器已启动（重启 + 备份）")
    return _scheduler


def reload_scheduler():
    global _scheduler, _restart_enabled, _restart_hour, _restart_minute
    if _scheduler is None:
        return init_scheduler()
    _restart_enabled, _restart_hour, _restart_minute = get_restart_config()
    try:
        _scheduler.remove_job('restart_job')
    except:
        pass
    if _restart_enabled:
        trigger = CronTrigger(hour=_restart_hour, minute=_restart_minute)
        _scheduler.add_job(perform_restart, trigger, id='restart_job', replace_existing=True)
        next_run = get_next_run_time()
        if next_run:
            print(f"⏰ 定时重启已更新，下次重启时间: {next_run.strftime('%Y-%m-%d %H:%M:%S')}")
    else:
        print("⏰ 定时重启已禁用")
    return _scheduler


def shutdown_scheduler():
    global _scheduler
    if _scheduler:
        _scheduler.shutdown()
        _scheduler = None