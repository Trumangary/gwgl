# -*- coding: utf-8 -*-
import sys
import os
import threading
import webbrowser
import tkinter as tk
from tkinter import ttk, messagebox
import subprocess
from datetime import datetime

try:
    import pystray
    from PIL import Image, ImageDraw
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False
    # 静默降级，不输出警告（由 main.py 控制）

from scheduler import get_restart_config, save_restart_config, reload_scheduler, perform_restart, get_next_run_time
from utils.backup import perform_backup, list_backups

_tray_icon = None


def create_tray_icon():
    if not HAS_TRAY:
        return None
    icon_size = 64
    image = Image.new('RGB', (icon_size, icon_size), color='white')
    draw = ImageDraw.Draw(image)
    draw.rectangle([12, 20, 52, 48], fill='#3498db', outline='#2c3e50', width=2)
    draw.rectangle([12, 20, 28, 32], fill='#2980b9', outline='#2c3e50', width=1)
    draw.text((26, 28), "📋", fill='white', font=None)
    
    icon = pystray.Icon(
        "公文追踪系统",
        image,
        "📋 公文追踪系统",
        menu=pystray.Menu(
            pystray.MenuItem("🌐 打开系统", on_open),
            pystray.MenuItem("💾 备份数据库", on_backup),
            pystray.MenuItem("📂 查看备份", on_view_backups),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🔄 重启设置", on_restart_settings),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🚪 关闭系统", on_quit)
        )
    )
    return icon


def on_open(icon, item):
    webbrowser.open('http://127.0.0.1:5000')


def on_backup(icon, item):
    def do_backup():
        success = perform_backup()
        if success:
            messagebox.showinfo("备份成功", "数据库已备份到 backups/ 目录")
        else:
            messagebox.showerror("备份失败", "数据库备份失败，请查看日志")
    threading.Thread(target=do_backup, daemon=True).start()


def on_view_backups(icon, item):
    def show_backups():
        backups = list_backups()
        if not backups:
            messagebox.showinfo("备份列表", "暂无备份文件")
            return
        recent = backups[:10]
        msg = "📂 最近的备份文件（最多10个）：\n\n"
        for b in recent:
            size_kb = b['size'] / 1024
            date_str = b['date'].strftime('%Y-%m-%d %H:%M:%S')
            msg += f"  📄 {b['name']}\n      {date_str}  ({size_kb:.1f} KB)\n"
        msg += f"\n备份目录: backups/"
        messagebox.showinfo("备份列表", msg)
    threading.Thread(target=show_backups, daemon=True).start()


def on_restart_settings(icon, item):
    threading.Thread(target=show_settings_window, daemon=True).start()


def on_quit(icon, item):
    """关闭系统（带确认对话框）"""
    root = tk.Tk()
    root.withdraw()
    try:
        if messagebox.askyesno("确认退出", "确定要关闭公文追踪系统吗？", parent=root):
            try:
                icon.stop()
            except:
                pass
            try:
                pid_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'gwgl.pid')
                if os.path.exists(pid_file):
                    os.remove(pid_file)
            except:
                pass
            os._exit(0)
        else:
            root.destroy()
    except Exception as e:
        print(f"退出异常: {e}，强制退出...")
        os._exit(0)


def show_settings_window():
    root = tk.Tk()
    root.title("重启设置")
    root.geometry("480x520")
    root.resizable(False, False)
    root.configure(bg='#f5f7fa')
    
    enabled, hour, minute = get_restart_config()
    main_frame = tk.Frame(root, bg='#f5f7fa', padx=25, pady=20)
    main_frame.pack(fill=tk.BOTH, expand=True)
    
    title = tk.Label(main_frame, text="🔄 重启设置", font=('Microsoft YaHei', 16, 'bold'),
                     bg='#f5f7fa', fg='#2c3e50')
    title.pack(anchor='w', pady=(0, 15))
    
    manual_frame = tk.LabelFrame(main_frame, text="📌 手动重启", font=('Microsoft YaHei', 12, 'bold'),
                                  bg='#f5f7fa', fg='#2c3e50', padx=15, pady=10)
    manual_frame.pack(fill=tk.X, pady=(0, 15))
    manual_desc = tk.Label(manual_frame, text="点击立即重启系统（会清空内存缓存）",
                           font=('Microsoft YaHei', 10), bg='#f5f7fa', fg='#888')
    manual_desc.pack(anchor='w')
    
    def do_restart():
        if messagebox.askyesno("确认重启", "确定要立即重启系统吗？\n重启会清空内存缓存，业务数据不会丢失。", parent=root):
            root.destroy()
            perform_restart()
    
    restart_btn = tk.Button(manual_frame, text="🔄 立即重启", command=do_restart,
                            bg='#3498db', fg='white', font=('Microsoft YaHei', 11),
                            relief=tk.FLAT, padx=20, pady=6)
    restart_btn.pack(anchor='w', pady=(8, 0))
    
    auto_frame = tk.LabelFrame(main_frame, text="⏰ 定时重启", font=('Microsoft YaHei', 12, 'bold'),
                                bg='#f5f7fa', fg='#2c3e50', padx=15, pady=10)
    auto_frame.pack(fill=tk.X, pady=(0, 15))
    
    enabled_var = tk.BooleanVar(value=enabled)
    enabled_cb = tk.Checkbutton(auto_frame, text="启用定时重启", variable=enabled_var,
                                 font=('Microsoft YaHei', 10), bg='#f5f7fa')
    enabled_cb.pack(anchor='w')
    
    time_frame = tk.Frame(auto_frame, bg='#f5f7fa')
    time_frame.pack(anchor='w', pady=(8, 0))
    
    hour_var = tk.IntVar(value=hour)
    minute_var = tk.IntVar(value=minute)
    
    time_label = tk.Label(time_frame, text="每天", font=('Microsoft YaHei', 10), bg='#f5f7fa')
    time_label.pack(side=tk.LEFT)
    hour_spin = tk.Spinbox(time_frame, from_=0, to=23, width=4, textvariable=hour_var,
                           font=('Microsoft YaHei', 10), justify='center')
    hour_spin.pack(side=tk.LEFT, padx=(5, 0))
    hour_label = tk.Label(time_frame, text="点", font=('Microsoft YaHei', 10), bg='#f5f7fa')
    hour_label.pack(side=tk.LEFT, padx=(2, 5))
    minute_spin = tk.Spinbox(time_frame, from_=0, to=59, width=4, textvariable=minute_var,
                             font=('Microsoft YaHei', 10), justify='center')
    minute_spin.pack(side=tk.LEFT, padx=(5, 0))
    minute_label = tk.Label(time_frame, text="分 自动重启", font=('Microsoft YaHei', 10), bg='#f5f7fa')
    minute_label.pack(side=tk.LEFT, padx=(2, 0))
    
    status_frame = tk.LabelFrame(main_frame, text="📊 当前状态", font=('Microsoft YaHei', 11, 'bold'),
                                  bg='#f5f7fa', fg='#2c3e50', padx=15, pady=10)
    status_frame.pack(fill=tk.X, pady=(0, 15))
    status_text = tk.Text(status_frame, height=4, bg='#f8f9fa', font=('Microsoft YaHei', 10),
                          relief=tk.FLAT, wrap=tk.WORD, borderwidth=0)
    status_text.pack(fill=tk.X)
    status_text.config(state=tk.NORMAL)
    
    def update_status():
        status_text.config(state=tk.NORMAL)
        status_text.delete('1.0', tk.END)
        current_enabled, _, _ = get_restart_config()
        if current_enabled:
            next_run = get_next_run_time()
            status_text.insert(tk.END, f"⏱️ 重启状态：已启用\n")
            if next_run:
                status_text.insert(tk.END, f"🕐 下次重启：{next_run.strftime('%Y-%m-%d %H:%M:%S')}")
            else:
                status_text.insert(tk.END, "🕐 下次重启：计算中...")
        else:
            status_text.insert(tk.END, "⏸️ 重启状态：已禁用")
        status_text.config(state=tk.DISABLED)
    
    update_status()
    
    btn_frame = tk.Frame(main_frame, bg='#f5f7fa')
    btn_frame.pack(fill=tk.X, pady=(0, 5))
    
    def save_settings():
        enabled_val = enabled_var.get()
        hour_val = hour_var.get()
        minute_val = minute_var.get()
        if hour_val < 0 or hour_val > 23:
            messagebox.showerror("错误", "小时应在 0-23 之间", parent=root)
            return
        if minute_val < 0 or minute_val > 59:
            messagebox.showerror("错误", "分钟应在 0-59 之间", parent=root)
            return
        if save_restart_config(enabled_val, hour_val, minute_val):
            reload_scheduler()
            update_status()
            messagebox.showinfo("成功", "重启设置已保存！", parent=root)
        else:
            messagebox.showerror("错误", "保存失败，请检查数据库", parent=root)
    
    save_btn = tk.Button(btn_frame, text="💾 保存设置", command=save_settings,
                         bg='#27ae60', fg='white', font=('Microsoft YaHei', 11),
                         relief=tk.FLAT, padx=20, pady=6)
    save_btn.pack(side=tk.LEFT, padx=(0, 10))
    
    def close_window():
        root.destroy()
    
    close_btn = tk.Button(btn_frame, text="关闭", command=close_window,
                          bg='#e9ecef', fg='#2c3e50', font=('Microsoft YaHei', 10),
                          relief=tk.FLAT, padx=15, pady=4)
    close_btn.pack(side=tk.LEFT)
    
    hint_label = tk.Label(main_frame, text="💡 定时重启可清理系统缓存，保持稳定运行",
                          font=('Microsoft YaHei', 9), bg='#f5f7fa', fg='#aaa')
    hint_label.pack(anchor='w', pady=(5, 0))
    
    root.update_idletasks()
    width = root.winfo_width()
    height = root.winfo_height()
    x = (root.winfo_screenwidth() // 2) - (width // 2)
    y = (root.winfo_screenheight() // 2) - (height // 2)
    root.geometry(f'+{x}+{y}')
    root.mainloop()


def run_tray():
    global _tray_icon
    if not HAS_TRAY:
        # 静默返回，由 main.py 决定是否启用
        return
    icon = create_tray_icon()
    if icon:
        _tray_icon = icon
        icon.run()


def stop_tray():
    global _tray_icon
    if _tray_icon:
        try:
            _tray_icon.stop()
        except:
            pass
        _tray_icon = None