# -*- coding: utf-8 -*-
import os
import shutil
import sqlite3
from datetime import datetime, timedelta
from config import DB_PATH, BASE_DIR
from utils.logger import log_operation

BACKUP_DIR = os.path.join(BASE_DIR, 'backups')
RETENTION_DAYS = 30


def ensure_backup_dir():
    if not os.path.exists(BACKUP_DIR):
        os.makedirs(BACKUP_DIR)
        print(f"📁 备份目录已创建: {BACKUP_DIR}")
    return BACKUP_DIR


def get_backup_filename():
    timestamp = datetime.now().strftime('%Y-%m-%d_%H%M%S')
    return f'gongwen_backup_{timestamp}.db'


def perform_backup():
    try:
        ensure_backup_dir()
        if not os.path.exists(DB_PATH):
            print(f"❌ 数据库文件不存在: {DB_PATH}")
            return False
        backup_name = get_backup_filename()
        backup_path = os.path.join(BACKUP_DIR, backup_name)
        # 使用 SQLite 在线备份 API：在 WAL 模式下也能保证备份一致性
        # （直接 copy .db 会丢失尚未 checkpoint 的 -wal 内容）
        src = sqlite3.connect(DB_PATH, timeout=10)
        dst = sqlite3.connect(backup_path)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()
        file_size = os.path.getsize(backup_path)
        log_operation('备份', 0, f'数据库备份: {backup_name}', f'大小: {file_size} 字节', '127.0.0.1')
        print(f"✅ 数据库备份成功: {backup_name} ({file_size} 字节)")
        clean_old_backups()
        return True
    except Exception as e:
        print(f"❌ 数据库备份失败: {e}")
        return False


def clean_old_backups():
    try:
        ensure_backup_dir()
        cutoff_date = datetime.now() - timedelta(days=RETENTION_DAYS)
        deleted_count = 0
        for filename in os.listdir(BACKUP_DIR):
            if not filename.startswith('gongwen_backup_') or not filename.endswith('.db'):
                continue
            filepath = os.path.join(BACKUP_DIR, filename)
            file_mtime = datetime.fromtimestamp(os.path.getmtime(filepath))
            if file_mtime < cutoff_date:
                os.remove(filepath)
                deleted_count += 1
                print(f"🗑️ 已删除旧备份: {filename}")
        if deleted_count > 0:
            print(f"✅ 清理了 {deleted_count} 个旧备份（超过 {RETENTION_DAYS} 天）")
    except Exception as e:
        print(f"⚠️ 清理旧备份失败: {e}")


def list_backups():
    try:
        ensure_backup_dir()
        backups = []
        for filename in os.listdir(BACKUP_DIR):
            if filename.startswith('gongwen_backup_') and filename.endswith('.db'):
                filepath = os.path.join(BACKUP_DIR, filename)
                size = os.path.getsize(filepath)
                mtime = datetime.fromtimestamp(os.path.getmtime(filepath))
                backups.append({'name': filename, 'size': size, 'date': mtime})
        backups.sort(key=lambda x: x['date'], reverse=True)
        return backups
    except Exception as e:
        print(f"⚠️ 列出备份文件失败: {e}")
        return []