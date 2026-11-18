# -*- coding: utf-8 -*-
import os
import sqlite3
import time
import uuid
from datetime import datetime
from werkzeug.utils import secure_filename
from config import DB_PATH, UPLOAD_FOLDER, DEFAULT_UNITS, DEFAULT_DEPARTMENTS, ALLOWED_EXTENSIONS

def get_file_size(filepath):
    if not os.path.exists(filepath):
        return '文件不存在'
    size = os.path.getsize(filepath)
    for unit in ['B', 'KB', 'MB', 'GB']:
        if size < 1024.0:
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} GB"

def get_units():
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        units = [row[0] for row in c.execute("SELECT name FROM laiwen_jiguan ORDER BY name").fetchall()]
        conn.close()
        return units if units else DEFAULT_UNITS
    except:
        return DEFAULT_UNITS

def get_departments():
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        depts = [row[0] for row in c.execute("SELECT name FROM zeren_bumen ORDER BY name").fetchall()]
        conn.close()
        return depts if depts else DEFAULT_DEPARTMENTS
    except:
        return DEFAULT_DEPARTMENTS

def get_next_xuhao():
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("SELECT MAX(xuhao) FROM gongwen")
        result = c.fetchone()[0]
        conn.close()
        return 1 if result is None else int(result) + 1
    except:
        return 1

def save_attachment(file, upload_folder):
    if file and file.filename:
        ext = file.filename.rsplit('.', 1)[1].lower() if '.' in file.filename else ''
        if ext in ALLOWED_EXTENSIONS:
            original_name = secure_filename(file.filename)
            # 毫秒时间戳 + 随机后缀，避免两台设备同一毫秒上传同名文件互相覆盖
            timestamp = int(time.time() * 1000)
            new_filename = f"{timestamp}_{uuid.uuid4().hex[:6]}_{original_name}"
            file.save(os.path.join(upload_folder, new_filename))
            return original_name, new_filename
    return None, None

def delete_attachment_file(filename, upload_folder):
    if filename:
        filepath = os.path.join(upload_folder, filename)
        if os.path.exists(filepath):
            os.remove(filepath)
            return True
    return False

def calculate_reminder_colors(row):
    if row is None:
        return '', ''
    yici_color = ''
    erci_color = ''
    status = row.get('zhuangtai', '') or ''
    pishi_date_str = row.get('pishi_date', '') or ''
    yici = (row.get('yici_yaozhang') or '').strip()
    erci = (row.get('erci_yaozhang') or '').strip()
    if status == '忽略':
        return '#e9ecef', '#e9ecef'
    if pishi_date_str:
        try:
            pishi_date = datetime.strptime(pishi_date_str, '%Y-%m-%d').date()
            days_diff = (datetime.now().date() - pishi_date).days
        except:
            days_diff = 0
    else:
        days_diff = 0
    if status == '存在问题' and days_diff > 7 and erci:
        return '#ffa500', '#ffa500'
    if status == '存在问题' and days_diff > 3:
        return '#ff6b6b', '#ff6b6b'
    if status == '推进中' and days_diff > 3 and not yici:
        yici_color = '#ffeb3b'
    if status == '推进中' and days_diff > 6 and not erci:
        erci_color = '#ffeb3b'
    return yici_color, erci_color

def split_batch_input(text):
    if not text:
        return []
    items = [item.strip() for item in text.replace('；', ';').split(';') if item.strip()]
    return items