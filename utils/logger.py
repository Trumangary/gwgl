# -*- coding: utf-8 -*-
import sqlite3
import json
from datetime import datetime
from config import DB_PATH

def log_operation(op_type, target_id=None, target_desc='', op_detail=None, ip_address=''):
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        if isinstance(op_detail, dict):
            op_detail = json.dumps(op_detail, ensure_ascii=False)
        elif op_detail is None:
            op_detail = ''
        else:
            op_detail = str(op_detail)
        op_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        c.execute('''
            INSERT INTO operation_log (op_time, op_type, target_id, target_desc, op_detail, ip_address)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (op_time, op_type, target_id, target_desc, op_detail, ip_address))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"日志记录失败: {e}")