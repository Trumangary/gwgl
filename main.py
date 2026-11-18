# -*- coding: utf-8 -*-
import sys
import os
import threading
import time
import atexit
import socket
from app import create_app
from models import init_db
from scheduler import init_scheduler
from werkzeug.serving import run_simple

def get_base_path():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    else:
        return os.path.dirname(os.path.abspath(__file__))

BASE_PATH = get_base_path()

def get_pid_file():
    return os.path.join(BASE_PATH, 'gwgl.pid')

def write_pid():
    pid_file = get_pid_file()
    with open(pid_file, 'w') as f:
        f.write(str(os.getpid()))
    return pid_file

def remove_pid():
    pid_file = get_pid_file()
    if os.path.exists(pid_file):
        try:
            os.remove(pid_file)
        except:
            pass

def check_and_lock():
    pid_file = get_pid_file()
    if os.path.exists(pid_file):
        try:
            with open(pid_file, 'r') as f:
                old_pid = int(f.read().strip())
            try:
                import ctypes
                kernel32 = ctypes.windll.kernel32
                handle = kernel32.OpenProcess(0x0001, False, old_pid)
                if handle:
                    kernel32.CloseHandle(handle)
                    import signal
                    os.kill(old_pid, signal.SIGTERM)
                    time.sleep(0.5)
                    print(f"⚠️ 已终止旧进程 (PID: {old_pid})")
            except:
                pass
        except:
            pass
        remove_pid()
    write_pid()
    return True

def get_local_ip():
    """获取本机局域网IP地址"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except:
        return '127.0.0.1'

def is_gui_available():
    """检测当前环境是否支持图形界面（托盘）"""
    if sys.platform.startswith('win'):
        return True
    # Linux/Unix 下检查 DISPLAY 环境变量
    return os.environ.get('DISPLAY') is not None

if __name__ == '__main__':
    os.chdir(BASE_PATH)
    check_and_lock()
    atexit.register(remove_pid)
    
    init_db()
    init_scheduler()
    
    app = create_app()
    
    # 仅当 GUI 可用时启动托盘
    tray_thread = None
    if is_gui_available():
        try:
            from tray import run_tray, stop_tray
            def start_tray():
                run_tray()
            tray_thread = threading.Thread(target=start_tray, daemon=False)
            tray_thread.start()
            print("✅ 托盘图标已启动")
        except Exception as e:
            print(f"⚠️ 托盘启动失败: {e}")
    else:
        print("ℹ️ 未检测到图形界面，托盘功能已禁用（纯服务器模式）")
        # 定义一个空函数，防止 finally 中调用出错
        def stop_tray():
            pass
    
    local_ip = get_local_ip()
    print(f"🌐 访问地址: https://{local_ip}:5000")
    print("🔒 HTTPS 已启用，仅允许配置的 IP 访问")
    
    try:
        # 使用 SSL 证书启动
        run_simple('0.0.0.0', 5000, app,
                   ssl_context=('cert.pem', 'key.pem'),
                   threaded=True,
                   use_debugger=False,
                   use_reloader=False)
    finally:
        print("🛑 服务正在关闭...")
        # 如果托盘已启动，则停止
        if tray_thread and tray_thread.is_alive():
            try:
                stop_tray()
            except:
                pass
        remove_pid()